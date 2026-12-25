"""Versioned, read-only prepared C instrument evidence. No audio decoding at runtime."""
from bisect import bisect_right
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import errno
import fcntl
import json
from math import isfinite, log2
import os
from pathlib import Path
import stat
from statistics import median
import tempfile
from threading import Lock
import zlib

from instrument_lab import (
    HOME as LEGACY_HOME, MAX_DECODED, MAX_MAP_PACKED, MAX_PACKED, ROOT,
    InstrumentView, _file_sig, audio_signature, fingerprints, locate,
    read_json_file, validate_annotations, validate_sidecar as validate_v1,
)
from neural_catalog import UID
from neural_map import PREFIX

HOME = ROOT.parent / "instrument-cues-v2"
SCHEMA = 2
EXTRACTOR = "instrument-lab-2"
MIN_SPACING_MS = 2500
MAX_ENTRANCES = 40
MAX_WINDOWS_V2 = 6
ROLES = ("voice", "bass", "other")
ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError,
          zlib.error, RecursionError)


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and isfinite(value)


def _name(track):
    if type(track) is not str or not 0 < len(track) <= 512 or not track.isprintable():
        return None
    return track.removeprefix(PREFIX) if track.startswith(PREFIX) and len(track) > len(PREFIX) else None


def _stamp(path, limit):
    item = path.lstat()
    if not stat.S_ISREG(item.st_mode) or not 0 < item.st_size <= limit:
        raise ValueError("not a bounded regular file")
    return (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)


def audio_stamp(song):
    """Notice replacements or changes, without opening or decoding a FLAC."""
    if song.audio is None:
        return None
    try:
        st = song.audio.resolve(strict=True).stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
            return None
        return dict(bytes=st.st_size, mtime_ns=st.st_mtime_ns, ctime_ns=st.st_ctime_ns,
                    dev=st.st_dev, ino=st.st_ino)
    except (OSError, RuntimeError):
        return None


def pitch_evidence(window):
    """Score a conservative sustained step from accepted pYIN bins, never a note name.

    Each side requires three closely spaced high-probability bins with bounded
    spread. Two internally stable groups must agree with the whole-window trend.
    The eligible interval begins after the latter group, not before its evidence.
    """
    total = window["total_frames"]
    voiced = window["reliable_frames"] / total if total else 0.
    trend = window["trend"]
    result = dict(voiced_fraction=round(voiced, 3), evidence_quality="unknown",
                  trend_delta_st=None, reaction_start_ms=None, reaction_end_ms=None)
    if window["pitch_status"] != "reliable":
        return result
    good = [(s["time_ms"], s["f0_hz"]) for s in window["samples"]
            if s["f0_hz"] is not None and _number(s["voiced_probability"], .80, 1.)]
    result["evidence_quality"] = "limited"
    if voiced < .45 or len(good) < 6:
        return result
    result["evidence_quality"] = "supported"
    if trend not in ("up", "down"):
        return result
    candidates = []
    a, b = window["start_ms"], window["end_ms"]
    for cut in range(3, len(good)-2):
        early, late = good[cut-3:cut], good[cut:cut+3]
        if (early[-1][0]-early[0][0] > 750 or late[-1][0]-late[0][0] > 750
                or not 0 < late[0][0]-early[-1][0] <= 950):
            continue
        x, y = [v for _, v in early], [v for _, v in late]
        if max(12*log2(max(z)/min(z)) for z in (x, y)) > 2.5:
            continue
        delta = 12*log2(median(y)/median(x))
        separation = 12*log2(min(y)/max(x) if trend == "up" else min(x)/max(y))
        if separation < .8 or not 1.8 <= (delta if trend == "up" else -delta) <= 10.:
            continue  # also veto common octave-confusion jumps
        start = max(a+700, late[-1][0]+125)
        end = min(b, start+1750)
        if end-start >= 650:
            candidates.append((abs(delta), -start, start, end, delta))
    if candidates:
        _, _, start, end, delta = max(candidates)
        result.update(trend_delta_st=round(delta, 2), reaction_start_ms=start, reaction_end_ms=end)
    return result


def validate_sidecar(body, song):
    if (type(body) is not dict or set(body) != {"schema","uid","duration_ms","map_digests",
            "audio_signature","audio_stamp","coverage","provenance","windows","cues","entrances"}
            or type(body["schema"]) is not int or body["schema"] != SCHEMA
            or type(body["provenance"]) is not dict or body["provenance"].get("extractor") != EXTRACTOR):
        raise ValueError("instrument sidecar v2 identity")
    legacy = {k: v for k, v in body.items() if k not in ("audio_stamp", "entrances")}
    validate_v1(legacy | {"schema":1}, song)
    if len(body["windows"]) > MAX_WINDOWS_V2:
        raise ValueError("too many v2 windows")
    audio = body["audio_stamp"]
    if body["coverage"] == "short-windows":
        if (type(audio) is not dict or set(audio) != {"bytes","mtime_ns","ctime_ns","dev","ino"}
                or any(type(x) is not int or x < 0 for x in audio.values())
                or any(audio[k] != body["audio_signature"][k] for k in ("bytes","mtime_ns"))):
            raise ValueError("v2 audio identity")
        align = body["provenance"].get("alignment")
        if (type(align) is not list or len(align) != len(body["windows"])
                or any(type(r) is not dict or r.get("start_ms") != w["start_ms"]
                       or not _number(r.get("lag_ms"), -15, 15)
                       or not _number(r.get("mix_sum_similarity"), .58, 1.)
                       for r, w in zip(align, body["windows"]))):
            raise ValueError("v2 audio alignment")
    elif audio is not None or body["entrances"]:
        raise ValueError("cached-only cannot enable a new runtime accent")
    for w in body["windows"]:
        if (w["end_ms"]-w["start_ms"] > 8000 or
                any(set(s)!={"time_ms","f0_hz","voiced_probability"} for s in w["samples"])
                or any(type(w.get(k)) is not type(v) or w.get(k) != v
                       for k,v in pitch_evidence(w).items())):
            raise ValueError("pitch evidence disagrees")
    entries = body["entrances"]
    if type(entries) is not list or len(entries) > MAX_ENTRANCES:
        raise ValueError("invalid entrance count")
    previous = -1
    known = {(c["start_ms"], c["end_ms"], c["role"], c["kind"]) for c in body["cues"]
             if c["source"] == "cached-stem-envelope"}
    for e in entries:
        if (type(e) is not dict or set(e) != {"evidence_ms","start_ms","end_ms","role",
                "kind","source","before","after","hold"} or e["source"] != "cached-stem-envelope"
                or e["role"] not in ROLES or e["kind"] not in ("entry","lift")
                or any(type(e[k]) is not int for k in ("evidence_ms","start_ms","end_ms"))
                or not previous <= e["start_ms"] < e["end_ms"] <= song.duration_ms
                or not 650 <= e["end_ms"]-e["start_ms"] <= 1700
                or e["start_ms"] < e["evidence_ms"]+1000
                or not any(w["start_ms"] <= e["start_ms"] < e["end_ms"] <= w["end_ms"]
                           for w in body["windows"])
                or not any((t,role,kind)==(e["evidence_ms"],e["role"],e["kind"]) and e["end_ms"]<=b
                           for t,b,role,kind in known)
                or not _number(e["before"], 0, 1) or not _number(e["after"], .25, 1)
                or not _number(e["hold"], .22, e["after"])
                or e["after"]-e["before"] < (.15 if e["kind"]=="lift" else .13)):
            raise ValueError("invalid entrance evidence")
        previous = e["start_ms"]
    return body


@dataclass(frozen=True, slots=True)
class CueEvent:
    start_ms: int
    end_ms: int
    evidence_ms: int
    role: str
    kind: str
    source: str
    trend_delta_st: float | None = None

    @property
    def identity(self):
        return self.kind, self.role, self.evidence_ms

    def public(self):
        return dict(start_ms=self.start_ms,end_ms=self.end_ms,evidence_ms=self.evidence_ms,
                    role=self.role,kind=self.kind,source=self.source,trend_delta_st=self.trend_delta_st)


@dataclass(frozen=True, slots=True)
class CuePlan:
    """Bounded immutable snapshot for one exact, verified C recording."""
    track: str
    uid: str
    events: tuple[CueEvent, ...]
    starts: tuple[int, ...]

    def at(self, position):
        if not _number(position, 0, 3*3600):
            return None
        t = float(position)*1000
        i = bisect_right(self.starts,t)-1
        return self.events[i] if i >= 0 and self.events[i].start_ms <= t < self.events[i].end_ms else None


def make_plan(track, uid, body):
    pitches = [CueEvent(w["reaction_start_ms"],w["reaction_end_ms"],w["start_ms"],
                        "voice","pitch-"+w["trend"],"local-pyin",w["trend_delta_st"])
               for w in body["windows"] if w["reaction_start_ms"] is not None]
    entrances = [CueEvent(e["start_ms"],e["end_ms"],e["evidence_ms"],e["role"],
                          e["kind"],e["source"]) for e in body["entrances"]]
    # A confirmed pitch contour wins over nearby lower-specificity entries.
    options = pitches+[e for e in entrances
                       if all(abs(e.start_ms-p.start_ms) >= MIN_SPACING_MS for p in pitches)]
    events = []
    for row in sorted(options, key=lambda d:(d.start_ms,d.kind,d.role)):
        if not events or row.start_ms-events[-1].start_ms >= MIN_SPACING_MS:
            events.append(row)
    return CuePlan(track,uid,tuple(events),tuple(e.start_ms for e in events))


def write_once(body, song, home=HOME):
    """Publish without replacing any v1 or prior v2 sidecar."""
    validate_sidecar(body,song)
    raw = json.dumps(body,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    packed = zlib.compress(raw,6)
    if len(raw)>MAX_DECODED or len(packed)>MAX_PACKED:
        raise ValueError("instrument sidecar too large")
    home = Path(home)
    if home.resolve()!=home.absolute():
        raise OSError("instrument directory is not isolated")
    home.mkdir(mode=0o700,exist_ok=True)
    target = home/(song.uid+".json.z")
    with os.fdopen(os.open(home/".lock",os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600),"wb") as lk:
        if not stat.S_ISREG(os.fstat(lk.fileno()).st_mode):
            raise OSError("invalid instrument lock")
        fcntl.flock(lk,fcntl.LOCK_EX|fcntl.LOCK_NB)
        fd, tmp = tempfile.mkstemp(prefix=".v2-",dir=home)
        try:
            with os.fdopen(fd,"wb") as out:
                out.write(packed);out.flush();os.fsync(out.fileno())
            try:
                os.link(tmp,target,follow_symlinks=False)
            except FileExistsError:
                if read_json_file(target,MAX_PACKED,compressed=True)!=body:
                    raise FileExistsError(errno.EEXIST,"v2 instrument sidecar already exists") from None
            os.unlink(tmp);tmp=None
            fd=os.open(home,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:os.fsync(fd)
            finally:os.close(fd)
        finally:
            if tmp is not None:os.unlink(tmp)
    return target


class CueView:
    def __init__(self, root=ROOT, home=HOME, legacy_home=None):
        self.root = Path(root)
        self.home = Path(home)
        self.legacy = InstrumentView(self.root, legacy_home or
                                     (LEGACY_HOME if self.root==ROOT else self.root.parent/"instrument-cues"))
        self.lock = Lock()
        self.cache = OrderedDict()

    def available(self):
        """Exact catalog choices with a sidecar (not a claim of validation)."""
        try:known = set(self.legacy.available())
        except ERRORS:known = set()
        try:
            data = read_json_file(self.root/"catalog.json",MAX_DECODED)
            if type(data) is dict:
                for name,entry in sorted(data.items()):
                    uid = entry.get("id") if type(entry) is dict else None
                    if len(known)>=32:break
                    if (_name(PREFIX+name)!=name or name.startswith(PREFIX)
                            or type(uid) is not str or not UID.fullmatch(uid)):
                        continue
                    try:_file_sig(self.home/(uid+".json.z"),MAX_PACKED)
                    except ERRORS:continue
                    known.add(PREFIX+name)
        except ERRORS:
            pass
        return sorted(known,key=str.casefold)[:32]

    def _load(self, track, uid=None):
        name = _name(track)
        if name is None:
            return "waiting",None,None,None
        try:song = locate(name,self.root)
        except ERRORS:return "invalid",None,None,None
        if uid is not None and uid!=song.uid:
            return "stale",song,None,None
        path = self.home/(song.uid+".json.z")
        try:
            if self.home.resolve()!=self.home.absolute():return "invalid",song,None,None
            stamp = _stamp(path,MAX_PACKED)
        except FileNotFoundError:return "missing",song,None,None
        except ERRORS:return "invalid",song,None,None
        try:maps = tuple(_stamp(p,MAX_MAP_PACKED) for p in song.maps.values())
        except ERRORS:return "stale",song,None,None
        stamps=(song.uid,stamp,maps,track)
        try:
            with self.lock:
                saved=self.cache.get(stamps)
            if saved is None:
                body=validate_sidecar(read_json_file(path,MAX_PACKED,compressed=True),song)
                if (body["map_digests"]!=fingerprints(song)
                        or tuple(_stamp(p,MAX_MAP_PACKED) for p in song.maps.values())!=maps
                        or _stamp(path,MAX_PACKED)!=stamp):
                    return "stale",song,None,None
                plan=make_plan(track,song.uid,body) if body["coverage"]=="short-windows" else None
                saved=(body,plan)
                with self.lock:
                    self.cache[stamps]=saved
                    self.cache.move_to_end(stamps)
                    while len(self.cache)>4:self.cache.popitem(last=False)
            body,plan=saved
            if (body["audio_stamp"] is not None and (audio_stamp(song)!=body["audio_stamp"]
                    or audio_signature(song)!=body["audio_signature"])):
                return "stale",song,None,None
            return "ready",song,body,plan
        except FileNotFoundError:
            return "stale",song,None,None
        except ERRORS:
            return "invalid",song,None,None

    def ready_plan(self, track, *, uid):
        """(status, immutable plan) for an exact runtime-proven UID; no v1 fallback."""
        if type(uid) is not str or not UID.fullmatch(uid):
            return "waiting",None
        status,_,body,plan=self._load(track,uid)
        if status!="ready":
            return status,None
        if plan is None:
            return "cached-only",None
        return ("ready" if plan.events else "no-supported-cues"),plan

    def prepare(self, track, *, uid):
        return self.ready_plan(track,uid=uid)[1]

    def read(self, track, *, position=None):
        status,song,body,plan=self._load(track)
        out=dict(schema=SCHEMA,status=status,track=track if _name(track) else None,position_s=None,
                 runtime_source=None,reaction_candidate=None,reason=status)
        if status=="missing":
            previous=self.legacy.read(track,position=position)
            if previous.get("status")=="ready":
                return out|previous|dict(schema=SCHEMA,runtime_source=None,reason="legacy-diagnostic-only")
            if previous.get("status") in ("invalid","stale"):
                return out|dict(status=previous["status"],reason="legacy-"+previous["status"])
            return out
        if status!="ready":
            return out
        pos = min(float(position),song.duration_ms/1000) if _number(position,0,song.duration_ms/1000+.2) else None
        windows=deepcopy(body["windows"])
        current=next((w for w in windows if w["start_ms"]<=pos*1000<w["end_ms"]),None) if pos is not None else None
        event=plan.at(pos) if plan is not None else None
        try:
            notes=validate_annotations(read_json_file(self.legacy.home/(song.uid+".annotations.json"),MAX_PACKED),song)
        except ERRORS:
            notes=[]
        if pos is None:reason="no-confirmed-position"
        elif not windows:reason="cached-evidence-only"
        elif event is not None:reason="candidate-only"
        elif current is None:reason="outside-analyzed-windows"
        elif current["pitch_status"]=="unknown":reason="unknown-pitch"
        else:reason="no-current-accent"
        return out|dict(status="ready", position_s=pos,duration_s=song.duration_ms/1000,
                       coverage=body["coverage"],windows=windows,active_window=current,cues=deepcopy(body["cues"]),
                       entrances=deepcopy(body["entrances"]),annotations=notes,provenance=deepcopy(body["provenance"]),
                       runtime_source="sidecar-v2" if plan is not None else None,
                       reaction_candidate=event.public() if event is not None else None,reason=reason)
