"""User-owned named musical presets. No playback, pilot selection, smoothing or hardware calls."""
from profile_paths import DATA_HOME
import json
import os
from pathlib import Path
import tempfile
import threading
import unicodedata

from music_visuals import DEFAULTS,LIMIT,settings as validate_settings

PROFILE=DATA_HOME/'presets.json'
KEYS=frozenset(("instrument_reaction","scheduler_v2","weak_percussion","room_effects","catalog_effect","color_separation",
                "mode","scene","genre","palette","hue","sensitivity","diversity","speed","saturation","offset","blink","red"))
MAX_PRESETS=64
MAX_TRACKS=2048
MAX_BYTES=1024*1024
DEFAULT_CONFIG={k:v for k,v in DEFAULTS.items() if k in KEYS}

def _name(v):
    if not isinstance(v,str):raise ValueError("Нужно название набора.")
    v=unicodedata.normalize("NFC",v.strip())
    if not 1<=len(v)<=64 or not v.isprintable() or v in ("__proto__","prototype","constructor"):
        raise ValueError("Название: от 1 до 64 печатных символов.")
    return v

def _track(v):
    return (type(v) is str and v.startswith("C · AI · ") and 0<len(v[9:]) and len(v)<=540 and v.isprintable())

def _preset(cfg,bri,*,partial=False):
    if type(bri) is not int or not 1<=bri<=LIMIT:raise ValueError(f"Яркость должна быть от 1 до {LIMIT}%.")
    if type(cfg) is not dict:raise ValueError("Некорректные настройки набора.")
    cfg=dict(cfg)
    if partial:cfg.pop("pilot",None)  # legacy browser sets carried a track; it is never imported
    # 0.0.x named presets lacked this new experimental, disabled flag.
    optional={"instrument_reaction"}
    if not partial and cfg and not cfg.keys()-KEYS and KEYS-cfg.keys()<=optional:
        for key in optional:cfg.setdefault(key,False)
    if not cfg or cfg.keys()-KEYS or (not partial and cfg.keys()!=KEYS):raise ValueError("Набор содержит недостающие или неизвестные поля.")
    validated=validate_settings(DEFAULT_CONFIG|cfg)
    return {"brightness":bri,"settings":{k:v for k,v in validated.items() if k in KEYS}}

def _valid_rev(x):return type(x) is int and 0<=x<=2**53-2

class PresetStore:
    def __init__(self,path=None):
        self.path=Path(path) if path is not None else None
        self.lock=threading.RLock()
        self.rev=0;self.names={};self.links={};self.error=None
        if self.path is None:return
        try:
            if self.path.is_symlink():raise ValueError("ссылка вместо файла")
            if not self.path.exists():return
            if not self.path.is_file() or self.path.stat().st_size>MAX_BYTES:raise ValueError("неподходящий файл")
            o=json.loads(self.path.read_text(encoding="utf-8"))
            if (type(o) is not dict or o.keys()!={"version","rev","presets","tracks"} or type(o["version"]) is not int
                    or o["version"]!=1 or not _valid_rev(o["rev"]) or type(o["presets"]) is not dict
                    or type(o["tracks"]) is not dict or len(o["presets"])>MAX_PRESETS or len(o["tracks"])>MAX_TRACKS):
                raise ValueError("неизвестный формат")
            names={}
            for k,v in o["presets"].items():
                if (_name(k)!=k or k.casefold() in {n.casefold() for n in names} or type(v) is not dict
                        or v.keys()!={"settings","brightness"}):raise ValueError("повреждённый набор")
                names[k]=_preset(v["settings"],v["brightness"])
            if not all(_track(k) and type(v) is str and v in names for k,v in o["tracks"].items()):
                raise ValueError("повреждённая привязка")
            self.names,self.links,self.rev=names,dict(o["tracks"]),o["rev"]
        except (OSError,ValueError,TypeError,KeyError,UnicodeError,RecursionError):
            self.error="Файл наборов не читается. Изменения не записаны, исходный файл сохранён."

    def snapshot(self,current_track=None):
        with self.lock:
            tr=current_track if _track(current_track) else None
            snapshot=dict(rev=self.rev,presets={n:dict(brightness=v["brightness"],settings=dict(v["settings"]))
                                                for n,v in sorted(self.names.items(),key=lambda kv:kv[0].casefold())},
                          track=tr,assigned=self.links.get(tr),uses={n:0 for n in self.names})
            for n in self.links.values():snapshot['uses'][n]+=1
            if self.error:snapshot["error"]=self.error
            return snapshot

    def _write(self,rev,names,links):
        if self.path is None:return
        data=json.dumps(dict(version=1,rev=rev,presets=names,tracks=links),ensure_ascii=False,
                        sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf8")
        if len(data)>MAX_BYTES:raise ValueError("Файл наборов достиг ограничения размера.")
        p=self.path;p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        if p.is_symlink():raise ValueError("Файл наборов заменён ссылкой; запись отменена.")
        fd,tmp=tempfile.mkstemp(prefix=p.name+".",suffix=".tmp",dir=p.parent)
        try:
            with os.fdopen(fd,"wb") as h:
                h.write(data);h.flush();os.fsync(h.fileno())
            os.replace(tmp,p)
        finally:
            try:os.unlink(tmp)
            except FileNotFoundError:pass

    def mutate(self,o,current_track=None):
        with self.lock:
            if self.error:raise ValueError(self.error)
            if type(o) is not dict or not _valid_rev(o.get("rev")) or o["rev"]!=self.rev:
                raise ValueError("Список наборов изменился. Обновите панель и повторите.")
            op=o.get("op")
            fields={"save":{"name","settings","brightness","track","replace"},"delete":{"name"},
                    "bind":{"name","track"},"clear":{"track"},"import":{"items"}}
            if type(op) is not str or op not in fields or o.keys()-({"rev","op"}|fields[op]):
                raise ValueError("Неизвестное действие с набором.")
            names=dict(self.names);links=dict(self.links);stats={}
            if op in ("bind","clear") or "track" in o:
                if not _track(current_track) or o.get("track")!=current_track:
                    raise ValueError("Карта не подтверждена или трек сменился.")
            name=_name(o.get("name")) if op in ("save","bind","delete") else None
            if op=="save":
                replace=o.get("replace",False)
                if type(replace) is not bool:raise ValueError("Некорректное подтверждение замены.")
                if name in names and not replace:raise ValueError("Набор уже есть. Подтвердите замену.")
                if name not in names and name.casefold() in {n.casefold() for n in names}:
                    raise ValueError("Название отличается от существующего только регистром.")
                names[name]=_preset(o.get("settings"),o.get("brightness"))
                if "track" in o:links[current_track]=name
            elif op=="delete":
                if name not in names:raise ValueError("Набор не найден.")
                del names[name];links={t:n for t,n in links.items() if n!=name}
            elif op=="bind":
                if name not in names:raise ValueError("Набор не найден.")
                links[current_track]=name
            elif op=="clear":
                links.pop(current_track,None)
            else:
                items=o.get("items")
                if type(items) is not list or len(items)>MAX_PRESETS:raise ValueError("Импорт: не более 64 наборов за раз.")
                count=0
                for row in items:
                    try:
                        if type(row) is not list or len(row)!=2:continue
                        n=_name(row[0]);v=row[1]
                        if len(names)>=MAX_PRESETS or n.casefold() in {x.casefold() for x in names}:continue
                        if type(v) is not dict or v.keys()!={"settings","brightness"}:continue
                        names[n]=_preset(v["settings"],v["brightness"],partial=True);count+=1
                    except (TypeError,ValueError,KeyError):continue
                stats=dict(imported=count,skipped=len(items)-count)
            if len(names)>MAX_PRESETS or len(links)>MAX_TRACKS:raise ValueError("Достигнут предел количества наборов или привязок.")
            if names!=self.names or links!=self.links:
                rev=self.rev+1
                if not _valid_rev(rev):raise ValueError("Исчерпан счётчик версии.")
                self._write(rev,names,links)
                self.names,self.links,self.rev=names,links,rev
            return self.snapshot(current_track)|stats
