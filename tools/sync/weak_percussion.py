"""Conservative, optional C mix-texture cue. No audio or device I/O here.

The cached classifier and spectral cues see the same mix. These are not
confirmed snares and must not feed an existing rhythm, brightness, scene,
or transport clock. The only output operation is an equal-budget hue swap
of one existing run on a packet already approved by the original sender.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import groupby
from math import isfinite
from statistics import median

from neural_map import GROUPS
from send_policy import protected


_SKIP_SECTIONS = frozenset(("start", "end", "silence", "drop", "break"))
_PAIR = {"#010201": "#010102", "#010102": "#010201"}
MAX_LOCAL_RUN = 26  # One natural compact band, <=13% of the 200-LED strip.
HOLD_CS = 100


def _distance(seq, tick):
    j = bisect_left(seq, tick)
    return min(tick-seq[j-1] if j else 100000,
               seq[j]-tick if j<len(seq) else 100000)


def _cut(rows, tick, before, after):
    return rows[max(0,(tick+before)//2):max(0,(tick+after)//2)]


def _onset_peak(rows, times, tick):
    a=bisect_left(times,tick-9)
    b=bisect_right(times,tick+9)
    return max((q for _,q in rows[a:b]),default=0)


def _groups(data, score, stems):
    m=score.m
    details,frames,onsets=data["details"],data["frames"],data["onsets"]
    if not details or len(details)!=len(frames) or not stems or not score.beats:
        return ()
    if abs(len(stems)-len(frames))>1:
        return ()
    mid,high=onsets[2:4]
    mid_ticks=[t for t,_ in mid]
    high_ticks=[t for t,_ in high]
    confirmed=sorted({t for t,q,c in score.kicks if q>=200}|{t for t,_ in score.accents})
    any_stem_drum=sorted({t for key in GROUPS for t in m["drums"][key]})
    candidates=[]
    for tick in m["mix"]["snare"]:
        if (_distance(m["drums"]["snare"],tick)<=8 or _distance(score.beats,tick)>8
                or _distance(confirmed,tick)<65 or _distance(any_stem_drum,tick)<=12
                or _distance(m["mix"]["kick"],tick)<=12):
            continue
        section=bisect_right(score.starts,tick)-1
        if section<0:
            continue
        a,b,label=m["segments"][section]
        if min(tick-a,b-tick)<30 or label in _SKIP_SECTIONS:
            continue
        kit=_cut(stems,tick,-35,36)
        hit=_cut(stems,tick,-8,10)
        if (not kit or not hit or median(r[2] for r in kit)>4
                or max(r[2] for r in kit)>10 or max(r[5] for r in hit)>22):
            continue
        if _onset_peak(mid,mid_ticks,tick)<50 or _onset_peak(high,high_ticks,tick)<100:
            continue
        attack=_cut(details,tick,-6,10)
        flux=_cut(frames,tick,-5,9)
        ref=sorted(r[3] for r in _cut(details,tick,-106,-20)+_cut(details,tick,20,106))
        q75=ref[int(.75*(len(ref)-1))] if ref else 0
        if (not attack or not flux or max(r[3] for r in attack)<max(75,1.25*q75)
                or max(r[2] for r in flux)<45):
            continue
        candidates.append(tick)

    groups=[]
    cluster=[]
    for tick in sorted(set(candidates)):
        if cluster and tick-cluster[-1]>100:
            if len(cluster)>=3 and cluster[-1]-cluster[0]>=60:
                groups.append(tuple(cluster))
            cluster=[]
        cluster.append(tick)
    if len(cluster)>=3 and cluster[-1]-cluster[0]>=60:
        groups.append(tuple(cluster))
    return tuple(groups)


class WeakPercussion:
    """Whole-track evidence plus a current-playback cursor, never a drum clock."""

    def __init__(self, data, score, stems):
        try:
            self.groups=_groups(data,score,stems) if data["id"]==score.m["id"] else ()
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            self.groups=()
        self.starts=tuple(g[0] for g in self.groups)
        self.previous=None
        self.pass_id=0
        self.active=None

    def reset(self):
        if self.previous is not None:
            self.pass_id+=1
        self.previous=self.active=None

    def view(self,tick,position):
        if type(tick) is not int or type(position) not in (int,float) or not isfinite(position):
            self.reset()
            return None
        previous=self.previous
        self.previous=(tick,position)
        if previous is None:
            return None
        last,raw=previous
        jump=tick-last
        if jump>18 or jump<-6 or position<raw-.08 or position>raw+.24:
            self.pass_id+=1
            self.active=None
            return None
        if jump>0:
            a,b=bisect_right(self.starts,last),bisect_right(self.starts,tick)
            if b==a+1:
                self.active=self.groups[a]
        group=self.active
        if not group:
            return None
        end=group[-1]+HOLD_CS
        if tick>=end:
            self.active=None
            return None
        if tick<group[0]:
            return None
        return dict(kind="weak_mix_texture",pass_id=self.pass_id,start_ms=10*group[0],
                    last_evidence_ms=10*group[-1],until_ms=10*end,map_ms=10*tick,
                    evidence_count=len(group))


def confirmed_room(snapshot):
    """Zero-based [a,b); fail closed on approximate or unavailable geometry."""
    if (type(snapshot) is not dict or snapshot.get("approximate") is not False
            or snapshot.get("warning") or snapshot.get("led_count")!=200):
        return None
    bounds=snapshot.get("boundaries")
    if (type(bounds) not in (tuple,list) or len(bounds)!=2
            or any(type(x) is not int for x in bounds)):
        return None
    a,b=bounds
    return (a,b) if 0<a<b<200 else None


def usable(f, cue, age):
    if (protected(f) or f.get("ai_section") in _SKIP_SECTIONS
            or type(age) not in (int,float) or not isfinite(age) or not 0<=age<=.16
            or type(cue) is not dict or cue.get("kind")!="weak_mix_texture"):
        return False
    try:
        a,t,b=(cue[k] for k in ("start_ms","map_ms","until_ms"))
        s=f["ai_left"]
        return (all(type(x) is int for x in (a,t,b)) and a<=t<b and t+1000*age<b
                and type(s) in (int,float) and isfinite(s) and s>=.65+age
                and f["kick_age"]>=65 and f["next_kick"]>=65+100*age)
    except (KeyError,TypeError):
        return False


@dataclass(frozen=True, slots=True)
class Patch:
    pixels: tuple
    a: int
    b: int
    before: str
    after: str


def accent_bulk(payload,room):
    """One calibrated hue change; equal RGB multiset and identical RLE spans."""
    if (type(payload) not in (tuple,list) or len(payload)!=200 or type(room) is not tuple
            or len(room)!=2 or any(type(x) is not int for x in room) or not 0<room[0]<room[1]<200):
        return None
    a,b=room
    runs=[]
    start=0
    for ink,probeg in groupby(payload):
        end=start+sum(1 for _ in probeg)
        runs.append((start,end,ink))
        start=end
    choices=[]
    for i,(start,end,ink) in enumerate(runs):
        n=end-start
        if not a<=start<end<=b or not 6<=n<=MAX_LOCAL_RUN or ink not in _PAIR:
            continue
        alt=_PAIR[ink]
        if (i>0 and runs[i-1][2]==alt) or (i+1<len(runs) and runs[i+1][2]==alt):
            continue  # Do not merge boundaries or alter packet cost.
        choices.append((abs(a+b-start-end),-n,start,end,ink,alt))
    if not choices:
        return None
    _,_,start,end,ink,alt=min(choices)
    pixels=tuple(payload[:start])+(alt,)*(end-start)+tuple(payload[end:])
    return Patch(pixels,start,end,ink,alt)
