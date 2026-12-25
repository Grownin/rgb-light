"""Review, authorize and apply exact low-code bulk pairs. No transport calls."""
from profile_paths import DATA_HOME
from collections import defaultdict
from hashlib import sha256
from itertools import groupby
import json
from math import dist
import os
from pathlib import Path
import re
import stat
import tempfile
from threading import Lock

PROFILE = DATA_HOME/'optical-palette.json'
_CODE = re.compile(r"#[0-9a-f]{6}")
_ID = re.compile(r"[0-9a-f]{24}")
MAX_PAIRS = 32
MAX_FILE = 4096


def _rgb(code):
    if type(code) is not str or _CODE.fullmatch(code) is None:
        return None
    return tuple(bytes.fromhex(code[1:]))


def _class(code):
    rgb=_rgb(code)
    return tuple(sorted(rgb)) if rgb is not None and 0<sum(rgb)<=7 else None


def _identity(value):
    return " ".join(value.casefold().split())


def _picked(row, codes):
    sample,seen=row["sample"],row["seen"]
    if len(seen)!=2:
        return None
    lookup={code:_rgb(mark.get("color")) for code,mark in zip(sample["codes"],seen)}
    return tuple(lookup[code] for code in codes) if all(lookup.get(code) is not None for code in codes) else None


def verified_pairs(records, controller):
    """Only explicit cross-position reports count. Similarity uses picker RGB
    as a coarse consistency veto, not as a light-meter reading or a LUT fit."""
    if type(controller) is not str or not controller:
        return []
    groups=defaultdict(list)
    for row in records:
        sample,ack=row.get("sample",{}),row.get("evidence",{})
        geometry=sample.get("geometry",{})
        if (sample.get("route")!="diy_upload" or sample.get("brightness") is not None
                or ack.get("controller")!=controller or type(ack.get("ack_ms")) not in (int,float)
                or geometry.get("layout") not in ("aba","bab") or not row.get("conditions")):
            continue
        codes=tuple(sorted(sample["codes"]))
        if len(codes)!=2 or codes[0]==codes[1] or _class(codes[0])!=_class(codes[1]) or not _class(codes[0]):
            continue
        key=(codes,geometry["led_count"],tuple(geometry["boundaries"]),_identity(row["conditions"]))
        groups[key].append(row)
    output=[]
    for (codes,total,bounds,conditions),rows in groups.items():
        if any(row["rating"] in ("weak","no") or row["relative"] in ("a_brighter","b_brighter") for row in rows):
            continue
        positives=[]
        for row in rows:
            if row["rating"]!="yes" or row["relative"]!="same":
                continue
            picked=_picked(row,codes)
            if picked and dist(*picked) >= 45:
                positives.append((row,picked))
        # Contradiction between any positive picked RGBs vetoes the candidate,
        # even if finding a cherry-picked subset of supporting rows were easy.
        if len(positives)<2 or any(
                max(dist(x,y) for x,y in zip(first,second))>62
                for i,(_,first) in enumerate(positives) for _,second in positives[i+1:]):
            continue
        by_layout={}
        for row,picked in reversed(positives):
            by_layout.setdefault(row["sample"]["geometry"]["layout"],(row,picked))
        if set(by_layout)!={"aba","bab"}:
            continue
        first,_=by_layout["aba"]
        second,_=by_layout["bab"]
        ids=[r["evidence"]["attempt_id"] for r in (first,second)]
        if ids[0]==ids[1]:
            continue
        support=[r["id"] for r in (first,second)]
        source=[{"id":r["id"],"attempt_id":r["evidence"]["attempt_id"],"seen":r["seen"]}
                for r in (first,second)]
        signature=json.dumps([controller,codes,total,bounds,conditions,source],sort_keys=True,separators=(",",":"))
        pair_id=sha256(signature.encode()).hexdigest()[:24]
        seen={code:[mark["color"] for row in (first,second) for c,mark in
                    zip(row["sample"]["codes"],row["seen"]) if c==code] for code in codes}
        output.append(dict(id=pair_id,route="diy_upload",codes=list(codes),controller=controller,
                           led_count=total,boundaries=list(bounds),conditions=first["conditions"],
                           support_ids=support,seen=seen))
    return sorted(output,key=lambda row:row["id"])


class OpticalPalette:
    """Approval and opt-in are separate; neither affects an existing session."""
    def __init__(self,path=PROFILE):
        self.path=Path(path) if path is not None else None
        self.lock=Lock()
        self.enabled=False
        self.approved=set()
        self.warning=""
        if self.path is not None:
            try:
                fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                with os.fdopen(fd,"rb") as handle:
                    info=os.fstat(handle.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_FILE:
                        raise ValueError("Некорректный файл палитры")
                    raw=handle.read(MAX_FILE+1)
                if len(raw)>MAX_FILE:
                    raise ValueError("Профиль слишком большой")
                data=json.loads(raw)
                if (type(data) is not dict or set(data)!={"schema","enabled","approved"}
                        or type(data["schema"]) is not int or data["schema"]!=1 or type(data["enabled"]) is not bool
                        or type(data["approved"]) is not list or len(data["approved"])>MAX_PAIRS
                        or any(type(x) is not str or not _ID.fullmatch(x) for x in data["approved"])
                        or len(set(data["approved"]))!=len(data["approved"])):
                    raise ValueError("Некорректный профиль палитры")
                self.enabled,self.approved=data["enabled"],set(data["approved"])
            except FileNotFoundError:
                pass
            except (OSError,ValueError,TypeError):
                self.warning="Этот профиль палитры не прочитался; подстановка отключена."

    def _store(self,enabled,approved):
        if self.warning:
            raise OSError("Хранилище палитры заблокировано")
        if self.path is not None:
            parent=self.path.parent
            parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            if parent.is_symlink():
                raise OSError("Некорректная папка палитры")
            name=None
            try:
                with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=parent,
                                                 prefix=".palette-",delete=False) as handle:
                    name=handle.name
                    json.dump(dict(schema=1,enabled=enabled,approved=sorted(approved)),handle,
                              separators=(",",":"))
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(name,self.path)
                name=None
            finally:
                if name is not None:
                    os.unlink(name)
        self.enabled,self.approved=enabled,approved

    def snapshot(self,candidates=()):
        with self.lock:
            known={pair["id"] for pair in candidates}
            return dict(enabled=self.enabled,approved_ids=sorted(self.approved & known),
                        stale_count=len(self.approved-known),stale_ids=sorted(self.approved-known),warning=self.warning)

    def set(self,candidate_id,approved,candidates):
        if type(candidate_id) is not str or _ID.fullmatch(candidate_id) is None or type(approved) is not bool:
            raise ValueError("Неверное решение о паре")
        known={pair["id"] for pair in candidates}
        if approved and candidate_id not in known:
            raise ValueError("Нет достаточных подтверждений для пары")
        with self.lock:
            rows=set(self.approved)
            if approved:
                rows.add(candidate_id)
            else:
                rows.discard(candidate_id)
            if len(rows)>MAX_PAIRS:
                raise ValueError("Сначала убери неподтверждённые пары")
            if rows!=self.approved:
                self._store(self.enabled,rows)

    def set_enabled(self,enabled):
        if type(enabled) is not bool:
            raise ValueError("Флаг палитры должен быть логическим")
        with self.lock:
            if self.enabled!=enabled:
                self._store(enabled,set(self.approved))

    def active(self,candidates):
        with self.lock:
            if not self.enabled:
                return []
            return [pair for pair in candidates if pair["id"] in self.approved]


def apply_calibrated_bulk(proposed,baseline,pairs,*,enabled=False,protected=False):
    """Colour-only adapter on a pre-existing optional bulk effect.

    Baseline = the already selected pre-decoration upload for this tick.
    Proposed = the already admitted optional depiction. Only runs where
    it already changed the baseline may get an exact route-approved hue.
    Preserve every run boundary, each pixel channel multiset and black mask.
    """
    current=tuple(proposed)
    if enabled is not True or protected is not False or not pairs:
        return current,0
    if len(current)!=len(baseline) or not 3<=len(current)<=400:
        return current,0
    by_base=defaultdict(set)
    for pair in pairs:
        if pair.get("route")!="diy_upload" or pair.get("led_count")!=len(current):
            continue
        codes=pair.get("codes",())
        if len(codes)!=2:
            continue
        a,b=codes
        group=_class(a)
        if group and group==_class(b) and a!=b:
            by_base[a].add(b)
            by_base[b].add(a)
    output=[]
    changes,start=0,0
    old_runs=0
    for code,run in groupby(current):
        length=sum(1 for _ in run)
        stop=start+length
        old=baseline[start]
        processed=code
        group=_class(code)
        if old!=code and group and _class(old)==group and all(c==old for c in baseline[start:stop]):
            options=[candidate for candidate in by_base.get(old,()) if _class(candidate)==group]
            if options:
                # A recognized requested tint already wins; otherwise only
                # choose an observed alternative to this exact base color.
                processed=min(options,key=lambda c:(dist(_rgb(c),_rgb(code)),c))
        if output and output[-1]==processed:
            return current,0
        output.extend([processed]*length)
        if processed!=code:
            changes+=length
        old_runs+=1
        start=stop
    if old_runs!=sum(1 for _ in groupby(output)):
        return current,0
    return tuple(output),changes
