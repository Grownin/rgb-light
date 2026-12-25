"""One local boolean for anonymous ACK recording, separate from all light settings."""
from profile_paths import DATA_HOME
import json,os,stat,tempfile
from pathlib import Path
PATH=DATA_HOME/'history-ack-preference.json'

def _path(path):
    path=Path(path)
    if not path.is_absolute() or path.parent.resolve()!=path.parent or not path.parent.is_dir():
        raise OSError("Не удалось открыть настройки архива")
    return path

def load(path=PATH):
    """Missing file on first launch defaults on; invalid/unreadable defaults off."""
    try:
        path=_path(path)
        try:fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
        except FileNotFoundError:return True
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=128:return False
            def pairs(seq):
                if len(seq)!=1:raise ValueError("invalid preference")
                return dict(seq)
            data=json.loads(f.read(129),object_pairs_hook=pairs)
        return data.get("enabled") is True if type(data) is dict and set(data)=={"enabled"} else False
    except (OSError,ValueError,TypeError,RecursionError):return False

def save(enabled,path=PATH):
    if type(enabled) is not bool:raise ValueError("Нужен переключатель архива")
    path=_path(path)
    try:
        if not stat.S_ISREG(path.lstat().st_mode):raise OSError("Недопустимый файл настройки архива")
    except FileNotFoundError:pass
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",prefix=".history-pref-",dir=path.parent,delete=False) as f:
            tmp=f.name;json.dump({"enabled":enabled},f,separators=(",",":"));f.flush();os.fsync(f.fileno())
        os.replace(tmp,path);tmp=None
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        if tmp is not None:
            try:os.unlink(tmp)
            except FileNotFoundError:pass
