"""Read-only bounded audition manifest. Never imports playback, radio or inference.
Selected map identity is reverified immediately before the explicit physical
standalone audition. No automatic music scheduling or arbitrary RGB input.
"""
from hashlib import sha256
import json,re
from pathlib import Path
from pilot_forms import ROOT
from neural_catalog import UID
from artist_colors import FILE
from primary_cues_012 import VARIANT

from profile_paths import DATA_HOME
PATH=DATA_HOME/"accent-audition-0210.json"
SCHEMA="accent-audition-0210-v1"
MAX_MANIFEST=128*1024
MAX_CATALOG=6*1024**2
HASH=re.compile("[0-9a-f]{64}")
ID=re.compile("[0-9a-f]{32}")
DARK={"#000001":0,"#000100":1}
SIZES={"b":16*1024**2,"c":16*1024**2,"stem":16*1024**2,"artist":2*1024**2,
       "style":2*1024**2,"pitch":2*1024**2,"primary_6s":48*1024**2}

def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _read(path,maximum):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or not 0<path.stat().st_size<=maximum:
        raise ValueError("Файл анализа недоступен.")
    with path.open("rb") as f:raw=f.read(maximum+1)
    if len(raw)>maximum:raise ValueError("Файл анализа превышает лимит.")
    return raw

def _int(n,lo,hi):return type(n) is int and lo<=n<=hi
def _sha(v):return type(v) is str and HASH.fullmatch(v) is not None

def load(path=PATH):
    data=json.loads(_read(path,MAX_MANIFEST))
    if type(data) is not dict or set(data)!={"schema","tracks"} or data["schema"]!=SCHEMA or type(data["tracks"]) is not list or len(data["tracks"])>64:
        raise ValueError("Неверный манифест проб.")
    tracks=[];cues={};seen=set()
    for t in data["tracks"]:
        if type(t) is not dict or set(t)!={"track","uid","duration_ms","source","raw","settings","smoothness","selected","protected"}:
            raise ValueError("Неверная запись трека.")
        name,uid,source,settings=t["track"],t["uid"],t["source"],t["settings"]
        if (type(name) is not str or not 1<=len(name)<=512 or not name.isprintable() or name in seen
                or type(uid) is not str or UID.fullmatch(uid) is None or not _int(t["duration_ms"],1,1200000)
                or not _sha(t["raw"]) or not _sha(settings) or not _int(t["smoothness"],0,100)
                or not _int(t["protected"],0,120000) or type(t["selected"]) is not list or len(t["selected"])>32
                or type(source) is not dict or set(source)!={"entry","maps"} or not _sha(source["entry"])
                or type(source["maps"]) is not dict or set(source["maps"])!=set(SIZES)
                or any(not _sha(source["maps"][k]) for k in ("b","c","stem","primary_6s"))
                or any(v is not None and not _sha(v) for v in source["maps"].values())):
            raise ValueError("Неверная привязка анализа.")
        seen.add(name);tracks.append(t)
        for c in t["selected"]:
            keys={"uid","track","position_ms","expected_rgb","section","phase_ms","reason","projected_ms",
                "simulated_selected_send_max_ms","simulated_protected_count","activated_draws","total_draws","manual_hold_ms","brightness","cue_id"}
            if type(c) is not dict or set(c)!=keys:raise ValueError("Неверный формат акцента.")
            position=c["position_ms"];color=c["expected_rgb"]
            cid=c["cue_id"]
            if (c["uid"]!=uid or c["track"]!=name or not _int(position,0,t["duration_ms"])
                    or not _int(c["phase_ms"],0,t["duration_ms"]+1000)
                    or type(color) is not str or color not in DARK or c["brightness"]!=3
                    or c["reason"] not in ("downbeat","cut","part") or type(c["section"]) is not str or len(c["section"])>48
                    or not _int(c["projected_ms"],500,1800) or c["manual_hold_ms"]!=max(1250,min(1800,c["projected_ms"]))
                    or not _int(c["simulated_selected_send_max_ms"],0,40)
                    or c["simulated_protected_count"]!=t["protected"] or not _int(c["total_draws"],1,100)
                    or not _int(c["activated_draws"],1,c["total_draws"])
                    or type(cid) is not str or ID.fullmatch(cid) is None or cid in cues
                    or cid!=digest((uid,name,position,color,source,settings))[:32]):
                raise ValueError("Акцент не соответствует проверенной карте.")
            cues[cid]=(t,c)
    return tracks,cues

def public(path=PATH):
    try:
        tracks,cues=load(path)
    except (OSError,ValueError,TypeError,KeyError):
        return {"available":False,"cues":[],"evaluated":[],"warning":"Нет проверенного локального манифеста проб."}
    return {"available":True,"cues":[dict(c) for t,c in cues.values()],
            "evaluated":[{"track":t["track"],"count":len(t["selected"])} for t in tracks],"warning":""}

def current_source(t,root=ROOT):
    root=Path(root)
    data=json.loads(_read(root/"catalog.json",MAX_CATALOG))
    entry=data.get(t["track"]) if isinstance(data,dict) else None
    if type(entry) is not dict or entry.get("id")!=t["uid"]:raise ValueError("Выбранная карта C изменилась.")
    uid=t["uid"];profile=root.parent.resolve()
    paths={"b":root/(uid+".rgbz"),"c":root.parent/"neural"/"maps"/(uid+".json.z"),
           "stem":root.parent/"neural"/"stems"/uid/"light.z","artist":root/FILE.name,
           "style":root/"styles.json","pitch":root.parent/"instrument-cues-v2"/(uid+".json.z"),
           "primary_6s":root.parent/"primary-analysis-v1"/VARIANT/(uid+".json.z")}
    result={}
    for k,p in paths.items():
        if not p.exists() and k not in ("b","c","stem","primary_6s"):result[k]=None;continue
        if not p.resolve().is_relative_to(profile):raise ValueError("Карта расположена вне профиля.")
        result[k]=sha256(_read(p,SIZES[k])).hexdigest()
    return {"entry":digest(entry),"maps":result}

def verify(cue_id,path=PATH,root=ROOT):
    if type(cue_id) is not str or ID.fullmatch(cue_id) is None:raise ValueError("Неверный акцент.")
    _,cues=load(path)
    if cue_id not in cues:raise ValueError("Акцент отсутствует в локальном плане.")
    t,c=cues[cue_id]
    if current_source(t,root)!=t["source"]:raise ValueError("Карта или признаки изменились. Нужен новый офлайн-план.")
    return dict(c),DARK[c["expected_rgb"]]
