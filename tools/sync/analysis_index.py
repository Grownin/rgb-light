"""Local fast path. A miss always goes through normal audio identification."""
import json
import pilot_analyze as pilot
import neural_map as nm
import stem_light

FILE = nm.HOME / 'analysis-index.json'


def stamp(path):
    st = path.stat()
    return [st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def entry(path, uid):
    files = (path, pilot.ROOT/(uid+'.rgbz'), nm.filename(uid),
             stem_light.directory(uid)/'light.z')
    return [uid, pilot.VERSION, nm.VERSION, stem_light.VERSION,
            *[stamp(f) for f in files]]


def load():
    try:
        data = json.loads(FILE.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def ready(index, path, ids):
    try:
        saved = index[str(path)]
        return saved[0] in ids and saved == entry(path, saved[0])
    except (KeyError, IndexError, OSError, TypeError, ValueError):
        return False


def save(index):
    pilot.atomic(FILE, json.dumps(index, ensure_ascii=False).encode())
