"""Read-only Instrument Lab view and isolated immutable sidecar storage.

This module has no audio/ML dependencies or hooks into light production.
Only the separate offline extractor may create a sidecar. A recorded
candidate is diagnostic evidence, never a lighting event or proven a note.
"""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import errno
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import threading
import zlib

from neural_catalog import UID
from neural_map import PREFIX
from pilot_forms import NAMES, ROOT
from verified_body_0216 import checkpoint, checkpoint_every

HOME = ROOT.parent / "instrument-cues"
SCHEMA = 1
MAX_PACKED = 512 * 1024
MAX_DECODED = 2 * 1024 * 1024
MAX_MAP_PACKED = 8 * 1024 * 1024
MAX_WINDOWS = 12
MAX_CUES = 240
MAX_SAMPLES = 80
ROLES = frozenset(("voice","bass","drums","other","guitar","keys","synth","wind","unknown"))


def _file_sig(path, limit):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:
        raise ValueError("invalid file shape")
    return st.st_size,st.st_mtime_ns,st.st_ino


def _handle(path):
    return os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb")


def read_json_file(path, limit, *, compressed=False, raw_limit=MAX_DECODED):
    with _handle(path) as fp:
        st=os.fstat(fp.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:
            raise ValueError("invalid file shape")
        pieces=[];remaining=st.st_size
        while remaining:
            checkpoint()
            chunk=fp.read(min(1024*1024,remaining))
            if not chunk:raise ValueError("input truncated")
            pieces.append(chunk);remaining-=len(chunk)
        end=os.fstat(fp.fileno())
        if (st.st_size,st.st_mtime_ns,st.st_ctime_ns)!=(end.st_size,end.st_mtime_ns,end.st_ctime_ns):
            raise ValueError("input changed during read")
        data=b"".join(pieces)
        del pieces
    if len(data)>limit:
        raise ValueError("input too large")
    if compressed:
        zip_reader=zlib.decompressobj()
        decoded=[];remaining=raw_limit
        for off in range(0,len(data),64*1024):
            checkpoint()
            out=zip_reader.decompress(data[off:off+64*1024],remaining+1)
            remaining-=len(out)
            if remaining<0:raise ValueError("invalid compression")
            decoded.append(out)
        data=b"".join(decoded)
        del decoded
        if len(data)>raw_limit or not zip_reader.eof or zip_reader.unused_data:
            raise ValueError("invalid compression")
    def invalid_constant(_):
        raise ValueError("non-finite JSON constant")
    def floating(value):
        result=float(value)
        if not math.isfinite(result):raise ValueError("non-finite JSON number")
        return result
    def unique(entries):
        checkpoint()
        result={}
        for k,v in entries:
            if k in result:raise ValueError("duplicate JSON key")
            result[k]=v
        return result
    checkpoint()
    try:return json.loads(data,parse_constant=invalid_constant,parse_float=floating,object_pairs_hook=unique)
    except RecursionError as exc:raise ValueError("JSON nesting bound") from exc


def file_digest(path, limit):
    h=hashlib.sha256()
    with _handle(path) as fp:
        st=os.fstat(fp.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:
            raise ValueError("invalid file shape")
        size=0
        while block:=fp.read(1024*1024):
            checkpoint()
            size+=len(block)
            if size>limit:
                raise ValueError("input too large")
            h.update(block)
        end=os.fstat(fp.fileno())
        if size!=st.st_size or st.st_mtime_ns!=end.st_mtime_ns or size!=end.st_size:
            raise ValueError("input changed during read")
    return h.hexdigest()


@dataclass(frozen=True)
class Song:
    name: str
    uid: str
    duration_ms: int
    b: Path
    c: Path
    light: Path
    audio: Path | None

    @property
    def maps(self):
        return {"b":self.b,"c":self.c,"light":self.light}


from profile_paths import LIBRARY_ROOT
_PRIMARY_CONTAINER_ROOT=LIBRARY_ROOT
_PRIMARY_CONTAINERS=frozenset((".mp3",".opus",".ape"))

def locate(name,root=ROOT,*,primary=False):
    if not isinstance(name,str) or not 0<len(name)<=512 or not name.isprintable() or name.startswith(PREFIX):
        raise ValueError("invalid track")
    from catalog_index_0216 import snapshot
    entry=snapshot(root).row(name)
    uid=entry.get("id") if isinstance(entry,dict) else None
    if not isinstance(uid,str) or not UID.fullmatch(uid):
        raise ValueError("map not in local catalogue")
    samples=int(uid.rsplit("-",1)[1])
    if samples<=0 or samples>8000*3*3600:
        raise ValueError("invalid duration")
    raw_path=entry.get("path")
    if not raw_path and name in NAMES:
        try:
            raw_path=read_json_file(root/"tracks.json",MAX_DECODED)[NAMES.index(name)]
        except (OSError,ValueError,IndexError,KeyError,TypeError):
            raw_path=None
    audio=Path(raw_path) if type(raw_path) is str and raw_path and len(raw_path)<8192 else None
    if audio and (not audio.is_absolute() or audio.suffix.lower()!=".flac"):
        # Legacy manual lab remains FLAC-only. Primary prepared sidecars may
        # bind their exact catalog container under the approved music volume.
        # No filename search, fallback rebinding, symlink, or decoded audio.
        try:
            if (not primary or entry.get("path")!=raw_path
                    or audio.suffix.lower() not in _PRIMARY_CONTAINERS
                    or _PRIMARY_CONTAINER_ROOT is None
                    or not audio.is_relative_to(_PRIMARY_CONTAINER_ROOT)
                    or audio.resolve(strict=True)!=audio
                    or not stat.S_ISREG(audio.lstat().st_mode)):
                audio=None
        except (OSError,ValueError,RuntimeError):
            audio=None
    return Song(name,uid,round(samples/8),root/(uid+".rgbz"),root.parent/"neural"/"maps"/(uid+".json.z"),
                root.parent/"neural"/"stems"/uid/"light.z",audio)


def locate_primary(name,root=ROOT):
    """Resolve an approved catalog path; primary runtime still checks source stamp and map hashes."""
    return locate(name,root,primary=True)

def fingerprints(song):
    return {name:file_digest(path,MAX_MAP_PACKED) for name,path in song.maps.items()}


def audio_signature(song):
    if song.audio is None:
        return None
    try:
        p=song.audio.resolve(strict=True)
        st=p.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size<=0:
            return None
        return {"bytes":st.st_size,"mtime_ns":st.st_mtime_ns}
    except OSError:
        return None


def _number(x,lo,hi):
    return type(x) in (int,float) and math.isfinite(x) and lo<=x<=hi


def _time(t,duration):
    return type(t) is int and 0<=t<=duration


def _digest(v):
    return (type(v) is str and len(v)==64 and all(c in "0123456789abcdef" for c in v))


def validate_annotations(body,song):
    if (type(body) is not dict or set(body)!={"schema","uid","annotations"}
            or body["schema"]!=SCHEMA or body["uid"]!=song.uid):
        raise ValueError("annotation identity")
    notes=body["annotations"]
    if type(notes) is not list or len(notes)>MAX_CUES:
        raise ValueError("annotation count")
    previous=-1
    for x in notes:
        if (type(x) is not dict or set(x)!={"start_ms","end_ms","role","label","source","certainty"}
                or x["source"]!="listener" or x["certainty"] not in ("heard","uncertain")
                or x["role"] not in ROLES
                or not isinstance(x["label"],str) or not 0<len(x["label"])<=150 or not x["label"].isprintable()
                or not _time(x["start_ms"],song.duration_ms) or not _time(x["end_ms"],song.duration_ms)
                or not previous<=x["start_ms"]<x["end_ms"]):
            raise ValueError("invalid manual annotation")
        previous=x["start_ms"]
    return notes


def validate_sidecar(body,song):
    if (type(body) is not dict or set(body)!={"schema","uid","duration_ms","map_digests","audio_signature",
         "coverage","provenance","windows","cues"} or type(body["schema"]) is not int or body["schema"]!=SCHEMA
            or body["uid"]!=song.uid or body["duration_ms"]!=song.duration_ms
            or body["coverage"] not in ("short-windows","cached-evidence-only")):
        raise ValueError("sidecar identity")
    maps=body["map_digests"]
    if type(maps) is not dict or set(maps)!={"b","c","light"} or not all(_digest(x) for x in maps.values()):
        raise ValueError("map fingerprint")
    p=body["provenance"]
    if (type(p) is not dict or p.get("mode") not in ("audio-verified","cached-only")
            or not isinstance(p.get("extractor"),str) or len(p["extractor"])>64):
        raise ValueError("provenance")
    windows,cues=body["windows"],body["cues"]
    if type(windows) is not list or len(windows)>MAX_WINDOWS or type(cues) is not list or len(cues)>MAX_CUES:
        raise ValueError("record count")
    audio=body["audio_signature"]
    if body["coverage"]=="short-windows":
        hashes=p.get("stem_sha256")
        if (p["mode"]!="audio-verified" or not windows or type(audio) is not dict or set(audio)!={"bytes","mtime_ns"}
                or not all(type(x) is int and x>0 for x in audio.values()) or type(hashes) is not dict
                or set(hashes)!={"vocals","bass","drums","other"} or not all(_digest(x) for x in hashes.values())):
            raise ValueError("unverified audio")
    elif windows or audio is not None or p["mode"]!="cached-only":
        raise ValueError("cached evidence cannot include F0")
    previous=0
    for w in windows:
        if (type(w) is not dict or not _time(w.get("start_ms"),song.duration_ms)
                or not _time(w.get("end_ms"),song.duration_ms) or not previous<=w["start_ms"]<w["end_ms"]
                or w.get("voice_present") not in (True,False,None)
                or (w.get("voice_present") is not None and type(w["voice_present"]) is not bool)
                or w.get("pitch_status") not in ("reliable","unknown") or w.get("trend") not in ("up","down","stable","unknown")
                or type(w.get("reliable_frames")) is not int or type(w.get("total_frames")) is not int
                or not 0<=w["reliable_frames"]<=w["total_frames"]<=4000):
            raise ValueError("invalid pitch window")
        previous=w["end_ms"]
        frequency=w.get("median_f0_hz")
        bounds=w.get("pitch_range_hz")
        if w["pitch_status"]=="unknown":
            if frequency is not None or bounds is not None or w["trend"]!="unknown":
                raise ValueError("unknown pitch has no value")
        elif (w.get("voice_present") is not True or not _number(frequency,50,1500)
                or type(bounds) is not list or len(bounds)!=2
                or any(not _number(x,50,1500) for x in bounds) or bounds[0]>bounds[1]):
            raise ValueError("invalid F0")
        bins=w.get("samples")
        if type(bins) is not list or len(bins)>MAX_SAMPLES:
            raise ValueError("too many samples")
        last=w["start_ms"]-1
        for s in bins:
            if (type(s) is not dict or not _time(s.get("time_ms"),song.duration_ms)
                    or not w["start_ms"]<=s["time_ms"]<w["end_ms"] or s["time_ms"]<=last
                    or (s.get("voiced_probability") is not None and not _number(s["voiced_probability"],0,1))
                    or (s.get("f0_hz") is not None and (w["pitch_status"]!="reliable" or not _number(s["f0_hz"],50,1500)))):
                raise ValueError("invalid sample")
            last=s["time_ms"]
    previous=-1
    for c in cues:
        if (type(c) is not dict or not _time(c.get("start_ms"),song.duration_ms)
                or not _time(c.get("end_ms"),song.duration_ms) or not previous<=c["start_ms"]<c["end_ms"]
                or c.get("role") not in ROLES or c.get("kind") not in ("entry","lift","weak-percussion-cluster")
                or c.get("source") not in ("cached-stem-envelope","cached-mix-evidence")):
            raise ValueError("invalid cue")
        previous=c["start_ms"]
    return body


def write_once(body,song,home=HOME):
    """Publish after validating, without replacing any existing sidecar."""
    validate_sidecar(body,song)
    text=json.dumps(body,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    blob=zlib.compress(text,6)
    if len(text)>MAX_DECODED or len(blob)>MAX_PACKED:
        raise ValueError("sidecar too large")
    home.mkdir(parents=True,mode=0o700,exist_ok=True)
    if home.is_symlink() or home.resolve()!=home.absolute():
        raise OSError("sidecar directory is not isolated")
    target=home/(song.uid+".json.z")
    flags=os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK
    with os.fdopen(os.open(home/".lock",flags,0o600),"wb") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise OSError("invalid sidecar lock")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        fd,tmp=tempfile.mkstemp(dir=home,prefix=".cues-")
        try:
            with os.fdopen(fd,"wb") as output:
                output.write(blob);output.flush();os.fsync(output.fileno())
            try:
                # Same-filesystem atomic publish; unlike replace it cannot
                # suppress a prior result or change a prior inode.
                os.link(tmp,target,follow_symlinks=False)
            except FileExistsError:
                if read_json_file(target,MAX_PACKED,compressed=True)!=body:
                    raise OSError(errno.EEXIST,"an immutable sidecar already exists") from None
            os.unlink(tmp);tmp=None
            dirfd=os.open(home,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:os.fsync(dirfd)
            finally:os.close(dirfd)
        finally:
            if tmp is not None:os.unlink(tmp)
    return target


class InstrumentView:
    """Reuse verified bounded sidecars. Reading never opens PCM or starts a worker."""
    def __init__(self,root=ROOT,home=HOME):
        self.root=Path(root)
        self.home=Path(home)
        self._lock=threading.Lock()
        self._cache=OrderedDict()

    def available(self):
        """Known local C choices with a sidecar (availability, not approval)."""
        try:
            catalogue=read_json_file(self.root/"catalog.json",MAX_DECODED)
        except (OSError,ValueError,TypeError):
            return []
        if type(catalogue) is not dict:
            return []
        known=[]
        for name,entry in catalogue.items():
            uid=entry.get("id") if isinstance(entry,dict) else None
            if (type(name) is not str or not 0<len(name)<=500 or not name.isprintable()
                    or name.startswith(PREFIX) or type(uid) is not str or not UID.fullmatch(uid)):
                continue
            try:_file_sig(self.home/(uid+".json.z"),MAX_PACKED)
            except (OSError,ValueError):continue
            known.append(PREFIX+name)
            if len(known)>=32:break
        return sorted(known,key=str.casefold)

    def read(self,track,*,position=None):
        if (type(track) is not str or not track.startswith(PREFIX)
                or len(track)>512 or not track.isprintable()):
            return {"schema":1,"status":"waiting","track":None}
        out={"schema":1,"status":"invalid","track":track,"position_s":None}
        try:
            song=locate(track.removeprefix(PREFIX),self.root)
            target=self.home/(song.uid+".json.z")
            try:st=_file_sig(target,MAX_PACKED)
            except FileNotFoundError:return out|{"status":"missing"}
            s=(song.uid,st,tuple(_file_sig(p,MAX_MAP_PACKED) for p in song.maps.values()))
            with self._lock:
                body=self._cache.pop(s,None)
                if body is None:
                    body=validate_sidecar(read_json_file(target,MAX_PACKED,compressed=True),song)
                    if body["map_digests"]!=fingerprints(song):
                        return out|{"status":"stale"}
                self._cache[s]=body
                while len(self._cache)>3:self._cache.popitem(last=False)
            if body["audio_signature"] is not None and body["audio_signature"]!=audio_signature(song):
                return out|{"status":"stale"}
            out.update(status="ready",duration_s=song.duration_ms/1000,coverage=body["coverage"],
                       windows=deepcopy(body["windows"]),cues=deepcopy(body["cues"]),
                       annotations=[],provenance=deepcopy(body["provenance"]),active_window=None)
            try:
                out["annotations"]=validate_annotations(
                    read_json_file(self.home/(song.uid+".annotations.json"),MAX_PACKED),song)
            except (OSError,ValueError,KeyError,TypeError):
                pass
            if _number(position,0,song.duration_ms/1000+.2):
                pos=min(float(position),song.duration_ms/1000)
                out["position_s"]=pos
                for w in out["windows"]:
                    if w["start_ms"]<=pos*1000<w["end_ms"]:
                        out["active_window"]=w
                        break
            return out
        except (OSError,ValueError,KeyError,TypeError,IndexError,ArithmeticError,zlib.error):
            return out
