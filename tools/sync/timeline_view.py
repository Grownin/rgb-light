"""Read-only, bounded full-song view from the already stored C/B features.

The HTTP caller supplies the CURRENT verified C choice, never a URL/file
argument. The playhead is a live snapshot from the caller, not an estimate.
The lighting scheduler and transport never depend on this module.
"""
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import stat
import threading
import zlib

import artist_colors
import neural_map
from neural_catalog import UID
from neural_dynamics import Dynamics, Phrases
from pilot_analyze import VERSION as B_VERSION
from pilot_forms import ROOT
from pilot_genre import Profile
from pilot_kicks import schedule

MAX_CATALOG = 2 * 1024 * 1024
MAX_PACKED = 8 * 1024 * 1024
MAX_DECODED = 24 * 1024 * 1024
MAX_DURATION = 3 * 3600
MAX_POINTS = 768
MAX_SECTIONS = 256
MAX_DROPS = 160
CACHE_TRACKS = 3


def _name(track):
    if (not isinstance(track,str) or len(track)>512 or not track.isprintable()
            or not track.startswith(neural_map.PREFIX)):
        return None
    name=track.removeprefix(neural_map.PREFIX)
    return name if name and not name.startswith(neural_map.PREFIX) else None


def _stamp(path, limit):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:
        raise ValueError("not a bounded map")
    return st.st_mtime_ns,st.st_size,st.st_ino


def _read(path, limit, *, packed=False):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        st=os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:
            raise ValueError("not a bounded map")
        raw=stream.read(limit+1)
    if not 0<len(raw)<=limit:
        raise ValueError("map changed size")
    if packed:
        decoder=zlib.decompressobj()
        raw=decoder.decompress(raw,MAX_DECODED+1)
        if len(raw)>MAX_DECODED or not decoder.eof or decoder.unused_data:
            raise ValueError("invalid map compression")
    return json.loads(raw)


def _optional_stamp(path):
    try:
        return _stamp(path,MAX_CATALOG)
    except (OSError,ValueError):
        return None


def _sample(rows, limit):
    if len(rows)<=limit:
        return tuple(rows)
    if limit<=0:
        return ()
    if limit==1:
        return (rows[0],)
    return tuple(rows[i*(len(rows)-1)//(limit-1)] for i in range(limit))


def _accent_sample(rows,limit=MAX_POINTS):
    """Keep first/last and rare section accents while thinning a dense lane."""
    n=len(rows)
    if n<=limit:
        return tuple(rows)
    if limit<3:
        return _sample(rows,limit)
    chosen={0,n-1}
    accents=[i for i,(_,flag) in enumerate(rows) if flag and i not in chosen]
    chosen.update(_sample(accents,limit-len(chosen)))
    rest=[i for i in range(n) if i not in chosen]
    chosen.update(_sample(rest,limit-len(chosen)))
    return tuple(rows[i] for i in sorted(chosen))


def _in_range(t, duration):
    return type(t) is int and 0<=t<=round(duration*100)


def _point(t,duration):
    return min(duration,t/100)


def _sections(segments,duration):
    intervals=[]
    prev_end=0.
    for start,stop,label in segments:
        a,b=_point(start,duration),_point(stop,duration)
        if b<=a:
            continue
        if a<prev_end:
            raise ValueError("overlapping parts")
        if not label or not label.isprintable():
            raise ValueError("invalid section")
        if intervals and a==prev_end and intervals[-1][2]==label:
            intervals[-1]=(intervals[-1][0],b,label)
        else:
            intervals.append((a,b,label))
        prev_end=b
    return tuple(intervals)


def _tick_labels(data,score,duration,genres,tag):
    rows=data["frames"]
    detail=data.get("details")
    with_features=bool(detail and len(detail)==len(rows))
    cuts=()
    phrases=None
    if with_features:
        # Same existing cached-feature algorithms as Pilot.select(); no PCM,
        # dependencies on the hardware, files created or inference process.
        cuts=Dynamics(data,score).cuts
        genre=Profile(genres,tag,data).name
        if genre.endswith("метал") or genre=="электроника":
            phrases=Phrases(data,score,genre)
    candidates=tuple(sorted(score.kicks+([(t,235,0) for t in phrases.fills] if phrases else [])))
    drops=[]
    for a,b,label in score.m["segments"]:
        if label=="drop" and b>a:
            drops.append((_point(a,duration),_point(b,duration),"section-drop"))
    for t in cuts:
        if _in_range(t,duration):
            at=_point(t,duration)
            drops.append((at,at,"energy-cut"))
    if phrases is not None:
        for a,b,sparse in phrases.gaps:
            if phrases.electro and 360<=b-a<=600:
                kind="curtain"
            elif a in phrases.contrast.deep:
                kind="deep-gap"
            else:
                kind="sparse-gap" if sparse else "phrase-gap"
            start,stop=_point(a,duration),_point(b,duration)
            if stop>start:
                drops.append((start,stop,kind))
    return candidates,tuple(sorted(set(drops)))


@dataclass(frozen=True)
class Projection:
    duration: float
    sections: tuple
    starts: tuple
    beat_source: str
    beats: tuple
    downbeats: tuple
    mix_kicks: tuple
    confirmed_kicks: tuple
    candidates: tuple
    drops: tuple

    def read(self,track,position,sensitivity):
        sections=_sample(self.sections,MAX_SECTIONS)
        drops=_sample(self.drops,MAX_DROPS)
        p=(float(position) if type(position) in (int,float) and math.isfinite(position)
           and 0<=position<=self.duration+.20 else None)
        if p is not None:
            p=min(p,self.duration)
        section=None
        if p is not None and self.sections:
            bound=min(p,math.nextafter(self.duration,0.))
            j=bisect_right(self.starts,bound)-1
            if j>=0 and self.sections[j][0]<=bound<self.sections[j][1]:
                section=self.sections[j]
        accepted=tuple((t,a) for t,a in schedule(self.candidates,sensitivity) if _in_range(t,self.duration))
        tracks={}
        counts={"sections":len(self.sections),"drops":len(self.drops),
                "accepted_kicks":len(accepted)}
        for k,seq in (("beats",self.beats),("downbeats",self.downbeats),
                      ("mix_kicks",self.mix_kicks),("confirmed_kicks",self.confirmed_kicks)):
            tracks[k]=[_point(t,self.duration) for t in _sample(seq,MAX_POINTS)]
            counts[k]=len(seq)
        draw_sections=[_section(s) for s in sections]
        draw_drops=[dict(start_s=a,end_s=b,kind=k) for a,b,k in drops]
        draw_accepted=[dict(time_s=_point(t,self.duration),accent=a)
                       for t,a in _accent_sample(accepted)]
        shown={k:len(v) for k,v in tracks.items()} | {
            "sections":len(draw_sections),"drops":len(draw_drops),"accepted_kicks":len(draw_accepted)}
        return dict(schema=1,status="ready",track=track,duration_s=self.duration,
                    position_s=p,sensitivity=sensitivity,sections=draw_sections,
                    current_section=_section(section) if section is not None else None,
                    **tracks,accepted_kicks=draw_accepted,drops=draw_drops,
                    beat_source=self.beat_source,counts=counts,shown=shown,
                    truncated=shown!=counts)


def _section(s):
    a,b,label=s
    return dict(start_s=a,end_s=b,label=label)


def _make(data,m,uid,genres,tag):
    if (data["id"]!=uid or data["analyzer_version"]!=B_VERSION or data["rate"]!=8000
            or type(data["duration_samples"]) is not int
            or data["duration_samples"]!=int(uid.rsplit("-",1)[1])):
        raise ValueError("base map mismatch")
    duration=data["duration_samples"]/8000
    if not 0<duration<=MAX_DURATION or not data.get("frames"):
        raise ValueError("map length")
    score=neural_map.Score(neural_map.validate(m,uid,duration))
    sections=_sections(m["segments"],duration)
    if not sections:
        raise ValueError("no timeline sections")
    candidates,drops=_tick_labels(data,score,duration,genres,tag)
    def points(ticks):
        return tuple(sorted({t for t in ticks if _in_range(t,duration)}))
    source={"pilot":"legacy-fallback","unmetered":"unmetered"}.get(m.get("beat_source"),"ai")
    return Projection(duration,sections,tuple(a for a,_,_ in sections),source,
                      points(score.beats),points(score.downbeats),
                      points(m["mix"]["kick"]), points(t for t,q,_ in score.kicks if q>=200),
                      candidates,drops)


class TimelineView:
    """One shared instance per panel server; normally just one small cached view."""
    def __init__(self):
        self._lock=threading.Lock()
        self._cache=OrderedDict()
        self._catalog_stamp=None
        self._catalog={}

    def _load(self,name):
        catalog=ROOT/"catalog.json"
        stamp=_stamp(catalog,MAX_CATALOG)
        with self._lock:
            if stamp!=self._catalog_stamp:
                loaded=_read(catalog,MAX_CATALOG)
                if type(loaded) is not dict:
                    raise ValueError("invalid catalog")
                self._catalog,self._catalog_stamp=loaded,stamp
                self._cache.clear()
            entry=self._catalog.get(name)
            uid=entry.get("id") if isinstance(entry,dict) else None
            if type(uid) is not str or not UID.fullmatch(uid):
                raise ValueError("unknown map")
            original=ROOT/(uid+".rgbz")
            neural=ROOT.parent/"neural"/"maps"/(uid+".json.z")
            key=(name,uid,_stamp(original,MAX_PACKED),_stamp(neural,MAX_PACKED),
                 _optional_stamp(artist_colors.FILE))
            found=self._cache.pop(key,None)
            if found is None:
                # Match the original artist/genre profile used by playback.
                _,genres,tag=artist_colors.settings(name)
                found=_make(_read(original,MAX_PACKED,packed=True),
                            _read(neural,MAX_PACKED,packed=True),uid,genres,tag)
            self._cache[key]=found
            while len(self._cache)>CACHE_TRACKS:
                self._cache.popitem(last=False)
            return found

    def read(self,track,*,position=None,sensitivity=50):
        name=_name(track)
        if name is None:
            return dict(schema=1,status="waiting",track=None,position_s=None)
        if type(sensitivity) is not int or not 0<=sensitivity<=100:
            return dict(schema=1,status="unavailable",track=track,position_s=None)
        try:
            return self._load(name).read(track,position,sensitivity)
        except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError,ArithmeticError,zlib.error):
            return dict(schema=1,status="unavailable",track=track,position_s=None)
