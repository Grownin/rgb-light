"""Version-bound read-only catalog snapshot. No audio or source discovery."""
from collections import OrderedDict,defaultdict
from copy import deepcopy
from pathlib import Path
from threading import Lock
from types import MappingProxyType
from map_io_0216 import UID,file_stamp,read_json
CAP=2*1024**2
_lock=Lock()
_cache=OrderedDict()

class CatalogIndex:
    def __init__(self,rows):
        if type(rows) is not dict:raise ValueError("catalog shape")
        self._rows=rows
        ids,paths=defaultdict(list),defaultdict(list)
        for name,row in rows.items():
            if type(name) is not str or type(row) is not dict:continue
            uid=row.get("id")
            if type(uid) is str and UID.fullmatch(uid):ids[uid].append(name)
            path=row.get("path")
            if type(path) is str and Path(path).is_absolute():paths[path].append(name)
        self.by_uid=MappingProxyType({k:tuple(v) for k,v in ids.items()})
        self.by_path=MappingProxyType({k:tuple(v) for k,v in paths.items()})
    def row(self,name):
        return deepcopy(self._rows.get(name))
    def rows_copy(self):
        return deepcopy(self._rows)

def snapshot(root):
    path=Path(root)/"catalog.json"
    if path.resolve(strict=True)!=path.absolute():raise ValueError("noncanonical catalog path")
    before=file_stamp(path,CAP)
    with _lock:
        old=_cache.get(path)
        if old is not None and old[0]==before:
            _cache.move_to_end(path);return old[1]
        obj=CatalogIndex(read_json(path,CAP))
        if file_stamp(path,CAP)!=before:raise ValueError("catalog changed")
        _cache[path]=(before,obj);_cache.move_to_end(path)
        while len(_cache)>4:_cache.popitem(last=False)
        return obj
