"""Persist only explicitly selected new-picture controls, separately per profile."""
from profile_paths import DATA_HOME
import json,os,stat,tempfile
from pathlib import Path
PATH=DATA_HOME/'creative-preferences.json'
KEYS=("optional_conflict_rank","same_wire_creative","strict_c_priority")
OFF=dict.fromkeys(KEYS,False)

def _valid(o):
    return type(o) is dict and set(o)==set(KEYS) and all(type(o[k]) is bool for k in KEYS)

def _path(path):
    path=Path(path)
    if not path.is_absolute() or path.parent.resolve()!=path.parent or not path.parent.is_dir():raise OSError("Недоступен профиль настроек")
    return path

def load(path=PATH):
    try:
        p=_path(path); fd=os.open(p,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=512:return dict(OFF)
            def pairs(items):
                if len(items)!=len(dict(items)):raise ValueError("duplicate")
                return dict(items)
            data=json.loads(f.read(513),object_pairs_hook=pairs)
        return data if _valid(data) else dict(OFF)
    except (OSError,ValueError,TypeError,RecursionError):return dict(OFF)

def save(cfg,path=PATH):
    data={k:cfg.get(k) for k in KEYS}
    if not _valid(data):raise ValueError("Неверные переключатели")
    p=_path(path)
    try:
        if not stat.S_ISREG(p.lstat().st_mode):raise OSError("Недопустимый файл настроек")
    except FileNotFoundError:pass
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",prefix=".creative-pref-",dir=p.parent,delete=False) as f:
            tmp=f.name;json.dump(data,f,separators=(",",":"));f.flush();os.fsync(f.fileno())
        os.replace(tmp,p);tmp=None
        fd=os.open(p.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        if tmp is not None:
            try:os.unlink(tmp)
            except FileNotFoundError:pass
