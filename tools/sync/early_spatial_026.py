"""Whole-map timing windows for a C picture, plus a shadow-only live witness.

Inputs are bounded snapshots of an already selected C map. Nothing reads
audio, reanalyses a source, renders hypothetical colors, changes a queue, or
talks to a controller. A window reserves time, not authority to transmit.
"""
from bisect import bisect_right
from dataclasses import dataclass
from math import ceil,isfinite
import re
import threading

from send_policy import mandatory
from spatial_dwell_025 import match_intent, ordinary, restore_reserve, shape

MAX_CS=180_000
MAX_CUES=24000
MAX_WINDOWS=512
MIN_VIS=.30
FLOOR_COMPACT=.280
FLOOR_RESTORE=.120
GUARD_CS=ceil(100*(FLOOR_COMPACT+restore_reserve(FLOOR_RESTORE)+MIN_VIS))
_SEPARATE_CS=120
SECTIONS=frozenset(("verse","chorus","bridge","break","inst","solo","outro"))
UID=re.compile(r"[0-9a-f]{64}-[0-9]{1,12}\Z")


def number(v):
    return type(v) in (int,float) and isfinite(v)

@dataclass(frozen=True)
class Freeze:
    uid: str
    duration: int
    sensitivity: int
    sections: tuple
    reactions: tuple
    kicks: tuple
    blocked: tuple


def freeze(pilot,cfg):
    """Copy only metadata already in memory after Pilot.apply's real schedule."""
    data=getattr(pilot,"data",None)
    score=getattr(pilot,"neural",None)
    if type(data) is not dict or score is None:return None
    uid=data.get("id")
    if (type(uid) is not str or not UID.fullmatch(uid) or score.m.get("id")!=uid
            or cfg.get("mode")!="Авто" or cfg.get("blink")!="Мягкий ритм"
            or cfg.get("color_separation") is not True or type(cfg.get("sensitivity")) is not int
            or getattr(pilot,"sensitivity",None)!=cfg["sensitivity"]
            or not cfg.get("diversity")):
        return None
    dynamics=getattr(score,"dynamics",None)
    reactions=getattr(pilot,"reactions",None)
    if dynamics is None or reactions is None or not getattr(pilot,"stems",None):return None
    rate=data.get("rate");samples=data.get("duration_samples")
    if type(rate) is not int or rate<=0 or type(samples) is not int or samples<=0:return None
    duration=round(100*samples/rate)
    if not 0<duration<=MAX_CS:return None
    ticks=getattr(pilot,"ticks",())
    sections=score.m.get("segments",())
    rplan=reactions.plan
    if not (len(ticks)<=MAX_CUES and 0<len(sections)<=4096 and 0<len(rplan)<=8192):return None
    cuts=[]
    def points(vals,before,after):
        if len(vals)>MAX_CUES:raise ValueError("too many protected points")
        for t in vals:
            if type(t) is not int:raise ValueError("timing evidence")
            cuts.append((t-before,t+after))
    def ranges(vals, left=0,right=1, pad=0,tail=0):
        if len(vals)>MAX_CUES:raise ValueError("too many protected intervals")
        for row in vals:
            a,b=row[left],row[right]
            if type(a) is not int or type(b) is not int or b<=a:raise ValueError("protected interval")
            cuts.append((a-pad,b+tail))
    try:
        points(ticks,0,42) # existing kick and conservative post-rise release
        points(score.times,7,36)
        points(dynamics.cuts,19,116)
        points(dynamics.bass,19,61)
        ranges(dynamics.gradients,pad=8,tail=8)
        hats=getattr(pilot,"hats",None)
        if hats is not None:ranges(hats.spans,0,2,pad=8,tail=8)
        bass=getattr(pilot,"bass_lights",None)
        if bass is not None:points(bass.hits,14,117)
        phrases=getattr(pilot,"ai_phrases",None)
        if phrases is not None:
            ranges(phrases.gaps,pad=8,tail=8)
            points(phrases.fills,8,35);points(phrases.entries,8,280)
            contrast=phrases.contrast
            ranges(contrast.valleys,pad=8,tail=8)
            points(contrast.returns,8,480)
            for i,(name,_) in contrast.scenes.items():
                if name in ("Кульминация","Спектр","Полутон"):
                    a,b,_=sections[i];cuts.append((a,b))
        if len(cuts)>MAX_CUES:return None
        return Freeze(uid,duration,cfg["sensitivity"],tuple(tuple(x) for x in sections),
                      tuple((a,b,kind) for a,b,kind,*_ in rplan),tuple(ticks),tuple(cuts))
    except (TypeError,AttributeError,IndexError,ValueError):
        return None

@dataclass(frozen=True)
class Window:
    start: int
    stop: int
    barrier: int
    section: str
    kind: str
    def public(self):
        return {"from_s":self.start/100,"until_s":self.stop/100,
                "next_known_block_s":self.barrier/100,"section":self.section,"pattern_family":self.kind}

@dataclass(frozen=True)
class Plan:
    uid: str
    sensitivity: int
    windows: tuple
    times: tuple

    def at(self,tick,uid,sensitivity):
        if uid!=self.uid or sensitivity!=self.sensitivity or type(tick) is not int:return None
        i=bisect_right(self.times,tick)-1
        if i<0:return None
        w=self.windows[i]
        return w if tick<=w.stop else None


def compile_plan(data):
    if not isinstance(data,Freeze):return None
    d=data.duration
    if not data.kicks or not data.reactions or not 0<d<=MAX_CS or len(data.blocked)>MAX_CUES:return None
    good=[]
    for a,b in sorted(data.blocked):
        a,b=max(0,a),min(d,b)
        if a>=b:continue
        if good and a<=good[-1][1]:
            good[-1]=(good[-1][0],max(b,good[-1][1]))
        else:good.append((a,b))
    ends=tuple(x[1] for x in good)
    wins=[]
    rtimes=tuple(x[0] for x in data.reactions)
    prev=-_SEPARATE_CS
    for a,b,label in data.sections:
        if (label not in SECTIONS or b-a<155):continue
        # Stable selected C section, after the original onset. No use of
        # synthetic intro/pause frames, and no future playhead extrapolation.
        at=max(0,a+52,data.kicks[0]+42)
        barrier=min(d,b)
        if at>=barrier:continue
        k=bisect_right(ends,at)
        while at<barrier:
            if k<len(good) and good[k][0]<=at:
                at=max(at,good[k][1]);k+=1;continue
            right=min(barrier,good[k][0]) if k<len(good) else barrier
            start=max(at,prev+_SEPARATE_CS)
            while start+GUARD_CS<=right:
                j=bisect_right(rtimes,start)-1
                if j<0:
                    start=rtimes[0] if rtimes else right
                    if start<=at:break
                    continue
                r0,r1,kind=data.reactions[j]
                # Require existing live composition family to cover the
                # projected hold horizon, not measurement of future pixels.
                phase_stop=min(right,r1)
                if kind!="still" and start+GUARD_CS<=phase_stop:
                    w=Window(start,min(phase_stop-GUARD_CS,start+24),phase_stop,label,kind)
                    wins.append(w);prev=start
                    if len(wins)>=MAX_WINDOWS:
                        return Plan(data.uid,data.sensitivity,tuple(wins),tuple(x.start for x in wins))
                    start=max(start+_SEPARATE_CS,r1 if r1<=start else start+1)
                else:
                    if j+1>=len(rtimes):break
                    start=max(start+1,rtimes[j+1])
            at=right
            if k<len(good) and at==good[k][0]:
                at=good[k][1];k+=1
            elif at>=barrier:break
    return Plan(data.uid,data.sensitivity,tuple(wins),tuple(w.start for w in wins))


class PlanWorker:
    """One replaceable inert compile request, no disk or runtime IO."""
    def __init__(self):
        self.cv=threading.Condition()
        self.wanted=None
        self.pending=None
        self.result=None
        self.closed=False
        self.thread=threading.Thread(target=self._work,daemon=True,name="rgb-c-plan")
        self.thread.start()

    def submit(self,key,data):
        with self.cv:
            self.wanted=key
            self.pending=(key,data)
            self.result=None
            self.cv.notify()

    def current(self,key):
        with self.cv:
            if self.result is None or self.result[0]!=key:return None
            return self.result[1]

    def _work(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.closed or self.pending is not None)
                if self.closed:return
                key,data=self.pending
                self.pending=None
            try:plan=compile_plan(data)
            except (ValueError,TypeError,IndexError,AttributeError):plan=None
            with self.cv:
                if not self.closed and self.wanted==key:self.result=(key,plan)

    def close(self):
        with self.cv:
            self.closed=True;self.pending=None;self.cv.notify_all()
        self.thread.join(timeout=.20)


def witness(w, f, ctx, intent, fill_rgb, now, evidence, policy):
    """One same-epoch shadow verdict. This function cannot commit."""
    if w is None or not ordinary(f) or f.get("ai_section")!=w.section or f.get("composition_kind")!=w.kind:
        return "source",None
    p=ctx.get("position_s");a=f.get("advance");g=ctx.get("generation_s")
    if not all(number(x) for x in (p,a,g,now)) or not 0<=now-g<=.12:return "stale",None
    tick=round(p*100)+round(a/10)
    if not w.start<=tick<=w.stop:return "stale",None
    if mandatory(f) or any(f.get(k) for k in ("weak_mix_texture","primary_reaction_candidate","arrangement_candidate")):
        return "priority",None
    approved=shape(intent)
    if approved is None or match_intent(fill_rgb,intent) is None:return "intent_not_compact",None
    if evidence.get("phase")!="warm":return "cold",{"warm_reason":evidence.get("reason")}
    bulk=evidence.get("compact_s");rest=evidence.get("recovery_s")
    if not all(number(x) for x in (bulk,rest)) or bulk<FLOOR_COMPACT or rest<FLOOR_RESTORE:return "unknown_cost",None
    # Existing deadline/blocked state wins, even if the separate evidence
    # appears favorable. This applies to shadow planning too.
    if 1 not in policy.lanes or "fill" not in policy.lanes:return "existing_missing_cost",None
    status=policy.deadline(f,g,now,approved.runs,rest)
    if status!="allow":return "existing_"+status,None
    limit=g+min((w.barrier-tick)/100,f["next_kick"]/100.,f["ai_left"])
    remaining=limit-now-bulk-restore_reserve(rest)
    if remaining<MIN_VIS:return "projected_short",{"available_ms":round(remaining*1000)}
    return "eligible",{"runs":approved.runs,"palette":approved.public()["palette"],
                       "available_ms":round(remaining*1000),"compact_bound_ms":round(1000*bulk),
                       "restoration_bound_ms":round(1000*rest)}
