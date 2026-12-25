"""Isolated compatibility catalogue. Only mapped C choices may reach hardware."""
import json
import re

from pilot_forms import ROOT
from neural_map import PREFIX
from music_follow import AUTO

MAX_PACKED = 16 * 1024**2
UID = re.compile(r"[a-f0-9]{64}-[0-9]{1,12}")


def exists(path):
    try:
        return not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= MAX_PACKED
    except OSError:
        return False


def choices():
    try:
        path=ROOT/"catalog.json"
        if not exists(path):
            return (AUTO,), {}
        catalog=json.loads(path.read_text())
        if not isinstance(catalog,dict):
            return (AUTO,), {}
    except (OSError,ValueError):
        return (AUTO,), {}
    labels={}
    for name,entry in catalog.items():
        if (not isinstance(name,str) or not 0<len(name)<=512 or not name.isprintable()
                or name.startswith(PREFIX) or not isinstance(entry,dict)):
            continue
        uid=entry.get("id")
        if not isinstance(uid,str) or not UID.fullmatch(uid) or not (
                exists(ROOT/(uid+".rgbz")) and exists(ROOT.parent/"neural"/"maps"/(uid+".json.z"))):
            continue
        tags=entry.get("tags")
        tags={k.casefold():v[:200] for k,v in tags.items() if isinstance(k,str) and isinstance(v,str)} if isinstance(tags,dict) else {}
        artist=tags.get("artist") or tags.get("albumartist") or ""
        title=tags.get("title") or name
        labels[PREFIX+name]=(artist,title)
    ordered=sorted(labels,key=lambda name:(labels[name][0].casefold(),labels[name][1].casefold(),name))
    return (AUTO,*ordered), labels
