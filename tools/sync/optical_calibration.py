"""Human color reports, tied to one fresh acknowledged static test only."""
from profile_paths import DATA_HOME
from datetime import datetime, timezone
from itertools import groupby
import json
import os
from pathlib import Path
from palette_test import wire_arguments
import re
import secrets
import stat
import tempfile
import threading
import time
import uuid

PROFILE = DATA_HOME/'optical-evidence.json'
LEGACY_PROFILE = PROFILE.with_name("optical-observations.json")
RELATIVE = {"same", "a_brighter", "b_brighter", "unsure"}
TTL = 180
MAX_RECORDS = 96
MAX_FILE = 256 * 1024
RGB = re.compile(r"#[0-9a-fA-F]{6}", re.ASCII)
RATINGS = {"yes", "weak", "no", "unrated"}
HISTORICAL = {
    "source": "user_report", "context": "Ранее: границы 47 / 111, рисунок A/B/A",
    "route": "diy_upload", "brightness": None,
    "runs": [[47, "#010201"], [64, "#010102"], [89, "#010201"]],
    "descriptions": [("#010201", "слабо-бирюзовый: стол и потолок"),
                     ("#010102", "синий: комната")],
}


class StaleSample(ValueError):
    pass


def command_sample(transition, brightness, view, ends, pixels):
    if view == "gradient":
        return dict(transition=transition, view=view, route="diy_upload", brightness=brightness,
                    codes=list(ends), payload={"runs":[[sum(1 for _ in run), code]
                                                       for code, run in groupby(pixels)]})
    code = ends[0 if view == "a" else 1]
    return dict(transition=transition, view=view, route="diy_fill", brightness=brightness,
                codes=[code], payload={"leds":len(pixels),"rgb":code[1:],"brightness":brightness})


def observed(rows, count):
    if type(rows) is not list or len(rows) != count:
        raise ValueError("Укажи наблюдение для данного образца")
    out = []
    for row in rows:
        if type(row) is not dict or set(row) != {"color", "name"}:
            raise ValueError("Неверное наблюдение цвета")
        color, name = row["color"], row["name"]
        if color is not None and (type(color) is not str or RGB.fullmatch(color) is None):
            raise ValueError("Неверный формат выбранного оттенка")
        if type(name) is not str or len(name) > 64 or (name and not name.strip().isprintable()):
            raise ValueError("Название оттенка: не более 64 печатных символов")
        out.append(dict(color=color.lower() if color else None,name=name.strip()))
    return out


def _saved(row):
    if type(row) is not dict or set(row) != {"id","sample","seen","rating","at"}:
        raise ValueError("Неверная запись")
    sample = row["sample"]
    if type(row["id"]) is not str or not re.fullmatch("[0-9a-f]{32}",row["id"]):
        raise ValueError("Неверный ID")
    if type(row["at"]) is not str or len(row["at"]) > 40 or row["rating"] not in RATINGS:
        raise ValueError("Неверная метка записи")
    if type(sample) is not dict or set(sample) != {"transition","view","route","brightness","codes","payload"}:
        raise ValueError("Неверный сохранённый образец")
    view, level, route, codes, body = (sample[k] for k in ("view","brightness","route","codes","payload"))
    if (view not in ("a","b","gradient") or type(level) is not int or level not in (2,3)
            or type(sample["transition"]) is not str or len(sample["transition"]) > 32
            or not isinstance(codes,list) or len(codes) != (2 if view == "gradient" else 1)
            or any(type(c) is not str or not RGB.fullmatch(c) for c in codes)):
        raise ValueError("Некорректные параметры образца")
    if route == "diy_fill":
        if view == "gradient" or type(body) is not dict or set(body) != {"leds","rgb","brightness"} or (
                type(body["leds"]) is not int or not 1 <= body["leds"] <= 400
                or body["rgb"] != codes[0][1:] or type(body["brightness"]) is not int or body["brightness"] != level):
            raise ValueError("Некорректная заливка")
    elif route == "diy_upload":
        if view != "gradient" or type(body) is not dict or set(body) != {"runs"}:
            raise ValueError("Некорректная загрузка")
        runs = body["runs"]
        if type(runs) is not list or not 1 <= len(runs) <= 400 or any(
                type(r) is not list or len(r) != 2 or type(r[0]) is not int or not 1 <= r[0] <= 400
                or type(r[1]) is not str or RGB.fullmatch(r[1]) is None for r in runs):
            raise ValueError("Некорректные серии загрузки")
        if sum(n for n,_ in runs) > 400 or [runs[0][1],runs[-1][1]] != codes:
            raise ValueError("Края не совпадают с образцом")
    else:
        raise ValueError("Неизвестный путь команды")
    return row | {"seen":observed(row["seen"],len(codes))}


def _notes(value):
    if type(value) is not str or len(value)>96 or (value.strip() and not value.strip().isprintable()):
        raise ValueError("Условия просмотра: до 96 печатных символов")
    return value.strip()


def _checked(row):
    if type(row) is not dict:
        raise ValueError("Некорректная запись")
    if "evidence" not in row:
        return _saved(row)
    if set(row)!={"id","sample","seen","rating","at","evidence","relative","conditions"}:
        raise ValueError("Некорректная запись доказательства")
    evidence=row["evidence"]
    if type(evidence) is not dict or set(evidence)!={"attempt_id","controller","ack_ms","ack_at"}:
        raise ValueError("Некорректное подтверждение команды")
    if type(evidence["attempt_id"]) is not str or not re.fullmatch("[0-9a-f]{32}",evidence["attempt_id"]):
        raise ValueError("Некорректный номер показа")
    device=evidence["controller"]
    if device is not None and (type(device) is not str or not 0<len(device)<=120 or not device.isprintable()):
        raise ValueError("Некорректный контроллер")
    ack=evidence["ack_ms"]
    if ack is not None and (type(ack) not in (int,float) or not 0<=ack<=120_000):
        raise ValueError("Некорректная задержка подтверждения")
    if type(evidence["ack_at"]) is not str or len(evidence["ack_at"])>40 or row["relative"] not in RELATIVE:
        raise ValueError("Некорректное подтверждение или оценка сравнения")
    if type(row["id"]) is not str or not re.fullmatch("[0-9a-f]{32}",row["id"]) or (
            type(row["at"]) is not str or len(row["at"])>40 or row["rating"] not in RATINGS):
        raise ValueError("Некорректный результат наблюдения")
    sample=row["sample"]
    if type(sample) is not dict:
        raise ValueError("Некорректное описание образца")
    if "geometry" in sample:
        wire_arguments(sample) # recompute allowlisted probe, reject edited raw data/geometry
        seen=observed(row["seen"],len(sample["codes"]))
    else:
        legacy=_saved({k:row[k] for k in ("id","sample","seen","rating","at")})
        seen=legacy["seen"]
    if sample["route"]=="diy_fill" and row["relative"]!="unsure":
        raise ValueError("Относительная яркость доступна только для пары в одном кадре")
    return row | {"seen":seen,"conditions":_notes(row["conditions"])}


def _read(path, legacy_only=False):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as handle:
        info=os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_FILE:
            raise ValueError("Профиль не является небольшим файлом")
        raw=handle.read(MAX_FILE+1)
    if len(raw)>MAX_FILE:
        raise ValueError("Профиль слишком большой")
    data=json.loads(raw)
    if (type(data) is not dict or set(data)!={"schema","records"} or type(data["schema"]) is not int
            or data["schema"] not in ((1,) if legacy_only else (1,2))
            or type(data["records"]) is not list or len(data["records"])>MAX_RECORDS):
        raise ValueError("Некорректная версия профиля")
    rows=[(_saved if data["schema"]==1 else _checked)(row) for row in data["records"]]
    attempts=[row["evidence"]["attempt_id"] for row in rows if "evidence" in row]
    if len({row["id"] for row in rows})!=len(rows) or len(set(attempts))!=len(attempts):
        raise ValueError("Повтор ID или физического показа")
    return rows


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class OpticalCalibration:
    def __init__(self,path=PROFILE,clock=time.monotonic,legacy_path=None):
        self.path = Path(path) if path is not None else None
        self.clock=clock
        self.lock=threading.Lock()
        self.latest=None
        self.rows=[]
        self.legacy=[]
        self.warning=""
        self._load()
        if legacy_path is not None:
            try:
                self.legacy=_read(Path(legacy_path),legacy_only=True)
            except (OSError,ValueError,TypeError):
                pass

    def _load(self):
        if self.path is None:
            return
        try:
            self.rows=_read(self.path)
        except FileNotFoundError:
            pass
        except (OSError,ValueError,TypeError):
            self.warning="Сохранённый профиль не прочитался. Запись отключена, чтобы не затереть наблюдения."

    def _commit(self,rows):
        if self.warning:
            raise OSError("Хранилище наблюдений заблокировано")
        if self.path is not None:
            parent=self.path.parent
            parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            if parent.is_symlink():
                raise OSError("Папка наблюдений не должна быть ссылкой")
            name=None
            try:
                with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=parent,
                                                 prefix=".optical-",delete=False) as handle:
                    name=handle.name
                    json.dump({"schema":2,"records":rows},handle,ensure_ascii=False,separators=(",",":"))
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(name,self.path)
                name=None
            finally:
                if name is not None:
                    os.unlink(name)
        self.rows=rows

    def snapshot(self):
        with self.lock:
            legacy=self.legacy+[r for r in self.rows if "evidence" not in r]
            known={r["id"] for r in self.rows}
            inherited=[r for r in self.legacy if r["id"] not in known]
            return {"records":list(self.rows)+inherited,"legacy_ids":[r["id"] for r in legacy],
                    "historical":HISTORICAL,"warning":self.warning}

    def pair_candidates(self,controller):
        from optical_palette import verified_pairs
        with self.lock:
            rows=list(self.rows)
        return verified_pairs(rows,controller)

    def invalidate(self):
        with self.lock:
            self.latest=None

    def acknowledge(self,sample,*,controller=None,ack_ms=None):
        if "geometry" in sample:
            wire_arguments(sample)
        evidence=dict(attempt_id=uuid.uuid4().hex,controller=controller,ack_ms=ack_ms,ack_at=_utc())
        with self.lock:
            self.latest=(secrets.token_urlsafe(18),self.clock(),sample,evidence)
            return self._ticket()

    def _ticket(self):
        if self.latest is None:
            return {}
        token,start,sample,evidence=self.latest
        remaining=TTL-(self.clock()-start)
        if remaining<=0:
            self.latest=None
            return {}
        return dict(sample_id=token,sample=sample,expires_in_s=int(remaining),evidence=evidence)

    def active(self):
        with self.lock:
            return self._ticket()

    def save(self,token,seen,rating,*,relative="unsure",conditions=""):
        if type(token) is not str or type(rating) is not str or rating not in RATINGS or (
                type(relative) is not str or relative not in RELATIVE):
            raise ValueError("Неверная отметка образца")
        with self.lock:
            if not self._ticket() or token!=self.latest[0]:
                raise StaleSample("Образец устарел или заменён. Покажи его заново.")
            sample,evidence=self.latest[2:]
            seen=observed(seen,len(sample["codes"]))
            if rating=="unrated" and not any(x["color"] or x["name"] for x in seen):
                raise ValueError("Выбери или опиши увиденный цвет либо поставь оценку")
            rows=list(self.rows)
            old=next((row for row in rows if row.get("evidence",{}).get("attempt_id")
                      ==evidence["attempt_id"]),None)
            if old is None and len(rows)>=MAX_RECORDS:
                raise ValueError("Лимит 96 наблюдений. Удали одно, чтобы записать новое.")
            if old is not None:
                rows.remove(old)
            row={"id":old["id"] if old else uuid.uuid4().hex,
                 "sample":sample,"seen":seen,"rating":rating,
                 "at":_utc(),"evidence":evidence,"relative":relative,"conditions":_notes(conditions)}
            rows.insert(0,_checked(row))
            self._commit(rows)
            return row

    def clear(self,record_id):
        if type(record_id) is not str or not re.fullmatch("[0-9a-f]{32}", record_id):
            raise ValueError("Выбери сохранённое наблюдение")
        with self.lock:
            if any(r["id"]==record_id for r in self.legacy) or any(
                    r["id"]==record_id and "evidence" not in r for r in self.rows):
                raise ValueError("Исторический отчёт доступен только для просмотра")
            rows=[r for r in self.rows if r["id"]!=record_id]
            if len(rows)==len(self.rows):
                raise ValueError("Наблюдение уже удалено")
            self._commit(rows)


def inherit_color_test(path=PROFILE, previous_path=None):
    """Read legacy observations as history without rewriting any source."""
    return OpticalCalibration(path,legacy_path=previous_path)
