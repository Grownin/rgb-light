"""Independent prepared-C source horizon and actual ordinary lead envelope.

Pure, bounded, no player/controller/audio/ACK fabrication. The source
predictor is copied from the current Pilot.apply arithmetic and verified
against actual virtual C. It is a veto/diagnostic, not a proof of the
counterfactual future ordinary dispatch after a skipped real fill.
"""
from dataclasses import dataclass,replace,asdict
from hashlib import sha256
import json
from math import isfinite,floor,ceil
from bisect import bisect_right
from collections import deque
import re
from passive_timing_0214 import valid_receipt,identity
from early_spatial_026 import Freeze,freeze as freeze_c
from c_cadence_0220 import protected_barrier

UID=re.compile(r"[0-9a-f]{64}-[1-9][0-9]{0,11}\Z")
MAX_HOP_WINDOW_CS=160
def num(x):return type(x) in (int,float) and isfinite(x)
def integer(x):return type(x) is int

@dataclass(frozen=True,slots=True)
class AdvanceModel:
    uid:str
    sensitivity:int
    mode:str
    soft:bool
    direct:bool
    offset_ms:int
    neural:bool
    ai_phrases:bool
    phrases:bool
    intro_cs:int
    smooth_until:float
    treble:bool
    treble_start_cs:int
    treble_end_cs:int
    sparse_spans:tuple
    leads:tuple
    duration_cs:int

def snapshot(pilot,cfg,*,direct):
    """Freeze only existing actual C timeline/advance metadata; no rendering."""
    data=getattr(pilot,"data",None)
    if type(data) is not dict or type(data.get("id")) is not str or not UID.fullmatch(data["id"]):return None
    if not isinstance(cfg,dict) or cfg.get("mode")!="Авто" or cfg.get("blink")!="Мягкий ритм" or type(direct) is not bool:return None
    if type(cfg.get("offset")) is not int or type(cfg.get("sensitivity")) is not int or getattr(pilot,"sensitivity",None)!=cfg["sensitivity"]:return None
    score=getattr(pilot,"neural",None);passages=getattr(pilot,"passages",None);phrases=getattr(pilot,"phrases",None)
    if score is None or getattr(score,"m",{}).get("id")!=data["id"] or passages is None:return None
    rate,n=data.get("rate"),data.get("duration_samples")
    if not integer(rate) or rate<=0 or not integer(n) or n<=0:return None
    try:
        spans=tuple(tuple(v) for v in passages.sparse_spans);leads=tuple(tuple(v) for v in passages.leads)
        if len(spans)>24000 or len(leads)>24000:return None
        if any(len(v)!=2 or any(not integer(x) for x in v) or v[1]<=v[0] for v in spans):return None
        if any(len(v)!=3 or any(not num(x) for x in v) or not integer(v[2]) or v[1]<=v[0] for v in leads):return None
        intro=int(phrases.intro) if phrases else 0
        smooth=float(getattr(pilot,"smooth_until",0.))
        tr=bool(phrases and phrases.treble)
        a=int(phrases.treble_start) if tr else 0
        b=int(phrases.treble_end) if tr else 0
        if not num(smooth) or smooth<0 or tr and not a<b:return None
        return AdvanceModel(data["id"],cfg["sensitivity"],cfg["mode"],True,direct,cfg["offset"],True,
            bool(getattr(pilot,"ai_phrases",None)),bool(phrases),intro,smooth,tr,a,b,spans,leads,round(100*n/rate))
    except (AttributeError,TypeError,ValueError,OverflowError):return None

def _ahead(m,t,normal,extra):
    lead=normal
    for start,end in m.sparse_spans:
        at=t+normal
        if start<=at<end:
            lead+=min(max(0,extra),min(at-start,end-at)//2)
            break
    return lead+next((ticks for a,b,ticks in m.leads if a*100<=t<b*100),0)

def advance(m,position,transport,sparse):
    """Exact original advance arithmetic, including Python's rounding.
    No use of future ACK or frame reconstruction; the original renderer
    remains authoritative and is not changed.
    """
    if type(m) is not AdvanceModel or not all(num(x) and x>=0 for x in (position,transport,sparse)):return None
    adv=round(100*min(.48,transport+(.0 if m.direct else .03)+max(0,-m.offset_ms)/1000))
    if m.neural and m.soft and m.mode=="Авто" and not transport:adv+=4
    if m.ai_phrases and m.soft and m.mode=="Авто":adv+=4
    if m.soft:
        if m.phrases and m.mode=="Авто":
            intro=m.intro_cs/100
            if position<m.smooth_until+1:
                lead=.04+.04*max(0.,min(1.,intro+1-position))
                bulk=max(.20,transport)
                blend=max(0.,min(1.,position-m.smooth_until+1))
                lead+=(bulk-lead)*blend
                lead+=(transport-bulk)*max(0.,position-m.smooth_until)
                adv+=round(100*(lead-transport))
            elif m.treble:
                a,b=m.treble_start_cs/100,m.treble_end_cs/100
                if a-1<=position<b+1:
                    mix=max(0.,min(1.,position-a+1,b-position))
                    lead=.04*mix+.20*(1-mix)
                    if position>=b:
                        lead+=(transport-.20)*(position-b)
                    adv+=round(100*(lead-transport))
        extra=max(0,min(95,round(100*(sparse-transport))))
        adv=_ahead(m,round(position*100),adv,extra)
    return adv

@dataclass(frozen=True,slots=True)
class Interval:
    lo:float
    hi:float
    def valid(self):return all(num(x) and x>=0 for x in (self.lo,self.hi)) and self.lo<=self.hi<=30
    def update(self,measurement,weight=.2):
        """Possible original EWMA from actual empirical measurement range.
        Not a fabricated missing actual ACK, and no exact authority."""
        if not self.valid() or type(measurement) is not Interval or not measurement.valid() or not num(weight) or not 0<weight<=1:return None
        # Original first sample initializes zero; keep both possibilities if
        # a range contains zero rather than guessing which path executed.
        candidates=[(1-weight)*self.lo+weight*measurement.lo,(1-weight)*self.hi+weight*measurement.hi]
        if self.lo==0:candidates.extend((measurement.lo,measurement.hi))
        return Interval(min(candidates),max(candidates))

def _plain_region(m,start,end):
    # Continuous-position intro/treble blend has additional non-linear
    # terms. Do not certify a horizon crossing one; original logic stays.
    if m.phrases and m.mode=="Авто":
        if start<m.smooth_until+1:return False
        if m.treble and start<m.treble_end_cs/100+1 and end>=m.treble_start_cs/100-1:return False
    return True

def advance_range(m,cursor_cs,transport,sparse):
    """Conservative integer advance set for exact CS raw position outside
    intro/treble blend. Monotonic base rounding, extra endpoints; enumerate
    every integer normal value and sparse ramp. Includes both zero-init
    branches, so never rounds an uncertainty into false precision."""
    if type(m) is not AdvanceModel or not integer(cursor_cs) or cursor_cs<0 or cursor_cs>=m.duration_cs:return None
    if type(transport) is not Interval or type(sparse) is not Interval or not transport.valid() or not sparse.valid():return None
    if not _plain_region(m,cursor_cs/100-.005,cursor_cs/100+.005):return None
    d=(.0 if m.direct else .03)+max(0,-m.offset_ms)/1000
    lows=round(100*min(.48,transport.lo+d));highs=round(100*min(.48,transport.hi+d))
    if m.ai_phrases and m.soft and m.mode=="Авто":lows+=4;highs+=4
    if m.neural and m.soft and m.mode=="Авто" and transport.lo==0:
        if transport.hi==0:lows+=4
        highs+=4
    extra_lo=max(0,min(95,round(100*(sparse.lo-transport.hi))))
    extra_hi=max(0,min(95,round(100*(sparse.hi-transport.lo))))
    vals=[_ahead(m,cursor_cs,t,e) for t in range(lows,highs+1) for e in (extra_lo,extra_hi)]
    return min(vals),max(vals)

@dataclass(frozen=True,slots=True)
class SourceReservation:
    model:AdvanceModel
    # An existing prepared-map protected barrier, not an ordinary call ledger.
    barrier:object
    events:tuple=()
    settings_sha:str|None=None
    @property
    def source_sha(self):
        return sha256(json.dumps((asdict(self.model),self.barrier.intervals,self.events,self.settings_sha),sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def refine_frozen(pilot,cfg,frozen=None,*,strict_minimal=False):
    """Refine an existing C Freeze only, suitable for old strict opt-in
    worker. No new path, timing update or renderer changes."""
    if frozen is None:frozen=freeze_c(pilot,cfg)
    if frozen is None:return None
    # Freeze's whole contrast scene windows are contextual caution, not
    # proof of a protected wire command at every tick. Keep their exact
    # entrance/exit edges, but do not blank a whole musical part. Preserve
    # every independently identified full native/blackout/gradient/gap
    # interval, score release, kick, accent and other original structural
    # cue. Existing current-frame mandatory check remains required.
    phrases=getattr(pilot,"ai_phrases",None)
    try:
        raw=list(frozen.blocked);events=[]
        def replace_one(old,new=(),from_end=False):
            indexes=range(len(raw)-1,-1,-1) if from_end else range(len(raw))
            for j in indexes:
                if raw[j]==old:
                    raw.pop(j);raw.extend(new);return
        contrast=getattr(phrases,"contrast",None)
        for i,(name,_) in (() if strict_minimal else getattr(contrast,"scenes",{}).items()):
            if name not in ("Кульминация","Спектр","Полутон"):continue
            a,b,_=frozen.sections[i]
            # Remove the specifically appended contextual occurrence from
            # the end; coincident earlier true protected interval stays.
            replace_one((a,b),((a-8,a+42),(b-8,b+42)),True)
        # HatPairs.apply cannot begin before hits[0]-140 even if its
        # padded search span starts at zero. Preserve exact potential active
        # interval but never veto an entire 65s intro merely because future
        # hats share the same span.
        for earliest,hits,end in getattr(getattr(pilot,"hats",None),"spans",()):
            if not hits:continue
            lo=max(earliest,hits[0]-140)
            replace_one((earliest-8,end+8),((lo-8,end+8),))
            events.append(("hat-pairs",hits[0],lo-8,end+8))
        # A low isolated BassLights candidate is deterministically discarded
        # by its actual apply() predicate, so is not a protected trail.
        bass_view=getattr(pilot,"bass_lights",None)
        hits=getattr(bass_view,"hits",());values=getattr(bass_view,"values",())
        if len(hits)!=len(values):return None
        for j,t in enumerate(hits):
            if values[j]<120 and (not j or t-hits[j-1]>200):
                replace_one((t-14,t+117))
            else:events.append(("bass-trail",t,t-14,t+117))
        score=pilot.neural;d=score.dynamics
        for t in pilot.ticks:events.append(("kick",t,t,t+42))
        for t in score.times:events.append(("accent",t,t-7,t+36))
        for t in d.bass:events.append(("bass-reserve",t,t-19,t-1))
        for t in d.cuts:events.append(("cut",t,t-19,t+116))
        for a,b,_ in d.gradients:events.append(("native-gradient",a,a-8,b+8))
        # Independent prepared layer entries are real C source cues (not an
        # artist guess or new six-source analysis). Holding across active
        # onset/lift would mask the old source reaction even if no drum hit.
        for cue in (() if strict_minimal else getattr(getattr(pilot,"layer_entries",None),"cues",())):
            if type(cue.tick) is not int or type(cue.stop) is not int:return None
            if cue.stop>cue.tick:
                raw.append((cue.tick,cue.stop))
                events.append(("layer-"+cue.role+"-"+cue.kind,cue.tick,cue.tick,cue.stop))
        frozen=replace(frozen,blocked=tuple(raw))
    except (TypeError,AttributeError,IndexError,ValueError):return None
    return frozen,tuple(sorted(events,key=lambda x:(x[2],x[3],x[0])))

def prepare(pilot,cfg,*,direct):
    model=snapshot(pilot,cfg,direct=direct)
    if model is None:return None
    refined=refine_frozen(pilot,cfg)
    if refined is None:return None
    frozen,events=refined
    barrier=protected_barrier(frozen,structural_only=False,edges_only=False)
    if barrier is None or barrier.uid!=model.uid or barrier.sensitivity!=model.sensitivity:return None
    try:cfg_sha=sha256(json.dumps(cfg,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    except (TypeError,ValueError):return None
    return SourceReservation(model,barrier,events,cfg_sha)

def source_horizon(plan,*,uid,sensitivity,raw_position_s,hold_s,return_s,queue_age_s,transport,sparse,observed_fill,settings_sha=None,ordinary_slot_s=None):
    """Known-source structural/rhythm veto PLUS local lead-envelope check.

    The receipt duration range is empirical, not a guaranteed future bound.
    A local stable result cannot certify later ordinary dispatch or an ACK
    that did not occur. All reasons are advisory/negative, never authorization.
    """
    def result(reason,**kw):return dict(reason=reason,extra_write_authority=False,skip_fill_authority=False,
                                        exact_future_cadence=False,**kw)
    if type(plan) is not SourceReservation or plan.model.uid!=uid or plan.model.sensitivity!=sensitivity:return result("unknown-source",veto=True)
    if plan.settings_sha is not None and settings_sha!=plan.settings_sha:return result("settings-unproven",veto=True)
    source_sha=plan.source_sha
    if (not all(num(x) for x in (raw_position_s,hold_s,return_s,queue_age_s,transport,sparse))
            or not 0<=raw_position_s<plan.model.duration_cs/100 or not .23<=hold_s<=.74
            or not .02<=return_s<=.30 or not 0<=queue_age_s<=.25 or transport<0 or sparse<0):
        return result("unknown-horizon",veto=True)
    if type(observed_fill) is not Interval or not observed_fill.valid() or observed_fill.lo<=0:return result("unknown-ordinary-ack-envelope",veto=True)
    if ordinary_slot_s is not None:
        # Ordinary baseline next_send is from its already selected sent_at.
        # If even observed real-tail+guard cannot fit before that next slot,
        # omitting this fill while advancing clock would inevitably alter
        # potential baseline dispatcher timing. Fit is still NOT authority.
        if not num(ordinary_slot_s) or ordinary_slot_s not in (.10,.18):
            return result("unknown-ordinary-slot",veto=True,source_sha=source_sha)
        if observed_fill.hi+.018>=ordinary_slot_s:
            return result("ordinary-release-tail-beyond-slot",veto=True,source_sha=source_sha,
                ordinary_slot_s=ordinary_slot_s,observed_upper_s=observed_fill.hi)
    start=max(0,floor(raw_position_s*100)-1)
    stop=ceil((raw_position_s+hold_s+return_s+queue_age_s)*100)+1
    if stop-start>MAX_HOP_WINDOW_CS or stop>=plan.model.duration_cs:return result("end-or-horizon-limit",veto=True)
    # If the next due ordinary fill were actually written, this is the old
    # transport EWMA interval it *could* have produced. Do not update actual
    # lead with it. Each possible cursor is included; later ordinary sends
    # may still change future lead, which is why no positive authority.
    possible=Interval(transport,transport).update(observed_fill)
    if possible is None:return result("unknown-ordinary-ack-envelope",veto=True)
    s=Interval(sparse,sparse)
    first_drift=None;latest=0;earliest=plan.model.duration_cs
    for t in range(start,stop+1):
        original=advance_range(plan.model,t,Interval(transport,transport),s)
        missing=advance_range(plan.model,t,possible,s)
        if original is None or missing is None:return result("unsupported-advance-region",veto=True,position_cs=t)
        earliest=min(earliest,t+min(original[0],missing[0]))
        latest=max(latest,t+max(original[1],missing[1]))
        if original!=missing or original[0]!=original[1]:
            if first_drift is None:first_drift=dict(raw_cs=t,actual_advance_cs=original,possible_missing_ack_advance_cs=missing)
    b=plan.barrier
    i=bisect_right(b.ends,earliest)
    if i<len(b.intervals) and b.intervals[i][0]<=latest:
        known=[dict(kind=k,source_cs=t,start_cs=a,stop_cs=z) for k,t,a,z in plan.events if z>=earliest and a<=latest][:16]
        return result("known-protected-C-source",veto=True,protected_interval_cs=b.intervals[i],source_sha=source_sha,
                      known_events=known,cursor_horizon_cs=(earliest,latest),first_lead_drift=first_drift)
    if first_drift:
        return result("lead-uncertainty",veto=True,source_sha=source_sha,cursor_horizon_cs=(earliest,latest),first_lead_drift=first_drift)
    return result("local-source-stable-future-dispatch-unproven",veto=False,source_sha=source_sha,cursor_horizon_cs=(earliest,latest),
                  empirical_fill_s=(observed_fill.lo,observed_fill.hi),possible_lead_s=(possible.lo,possible.hi))

class ActualOrdinaryEnvelope:
    """Bounded current ordinary fill observations. Source/session/epoch and
    real receipt continuity required. An empirical interval is *advisory*;
    never converts idle/delayed/creative ACK into ordinary fill feedback.
    """
    def __init__(self,device,uid,epoch,brightness,session,settings_sha):
        if not identity(device) or type(uid) is not str or not UID.fullmatch(uid) or type(epoch) is not int or not 0<=epoch or type(brightness) is not int or not 0<brightness<=100 or type(session) is not str or not session or not identity(settings_sha):raise ValueError("invalid binding")
        self.bind=(device,uid,epoch,brightness,session,settings_sha);self.last=None;self.rows=deque(maxlen=64)
    def clear(self):self.rows.clear();self.last=None
    def observe(self,*,device,uid,epoch,brightness,session,settings_sha,receipt,sent,ack,ordinary,route,confirmed,current,runs=1):
        if ((device,uid,epoch,brightness,session,settings_sha)!=self.bind or confirmed is not True or current is not True
                or not valid_receipt(receipt,device) or route not in ("fill","bulk") or type(runs) is not int or not 1<=runs<=200
                or route=="fill" and runs!=1 or not all(num(x) for x in (sent,ack))
                or not 0<=sent<ack or not .005<=ack-sent<=30):
            self.clear();return False
        stream=(receipt["link"],receipt["generation"]);prior=self.last
        if prior is not None:
            old,after,previous_ack,previous_route,previous_runs=prior
            if old==stream and (receipt["before"]<after or sent<previous_ack):
                self.rows.clear();return False
            if old!=stream or after!=receipt["before"]:
                self.rows.clear();prior=None
        self.last=(stream,receipt["after"],ack,route,runs)
        if ordinary is not True or route!="fill":
            # Preserve actual preceding route/receipt only, no lead training
            # on optional/bulk. A later actual fill can then be classified
            # correctly as return, never as ordinary direct-fill evidence.
            return False
        category="fill";count=1;gap=None
        if prior is not None:
            gap=sent-prior[2]
            if gap>1.25:gap=None
            elif prior[3]=="bulk":
                category="return-rapid" if gap<=.012 else "return-delayed";count=prior[4]
            else:category="direct"
        self.rows.append((ack,ack-sent,category,count,gap))
        return True
    def empirical(self,now,*,category="direct",runs=1,gap_s=None):
        if not num(now) or category not in ("fill","direct","return-rapid","return-delayed") or type(runs) is not int or not 1<=runs<=200:return None
        if category.startswith("return"):
            if not num(gap_s) or not 0<=gap_s<=1.25:return None
            if (category=="return-rapid")!=(gap_s<=.012):return None
        elif runs!=1:return None
        rows=[(cost,gap) for at,cost,kind,n,gap in self.rows if 0<=now-at<=120. and kind==category and n==runs]
        if category.startswith("return"):
            # Exact same return-gap class AND requested observed gap range.
            # Do not extrapolate a delayed return to rapid or vice versa.
            rows=[(cost,g) for cost,g in rows if g is not None and abs(g-gap_s)<=.075]
        xs=[cost for cost,_ in rows]
        return Interval(min(xs),max(xs)) if len(xs)>=3 else None

def prepared_source_horizon(plan,*,uid,sensitivity,settings_sha,raw_position_s,hold_s,return_s,queue_age_s,transport,sparse):
    """Read-only known-source explanation even without qualified ACK history.
    Uses actual current lead for map-specific horizon, not hypothetical
    missing ACK. A structural veto is useful; a clear map does not prove
    actual future ordinary reservation, lead stability or optical hold.
    """
    def result(reason,**kw):return dict(reason=reason,scope="prepared-source-only",skip_fill_authority=False,
        extra_write_authority=False,exact_future_cadence=False,**kw)
    if (type(plan) is not SourceReservation or uid!=plan.model.uid or sensitivity!=plan.model.sensitivity
            or plan.settings_sha is not None and settings_sha!=plan.settings_sha):
        return result("unknown-current-source",veto=True)
    if (not all(num(x) for x in (raw_position_s,hold_s,return_s,queue_age_s,transport,sparse))
            or not 0<=raw_position_s<plan.model.duration_cs/100 or not .23<=hold_s<=.74
            or not .02<=return_s<=.30 or not 0<=queue_age_s<=.25 or transport<0 or sparse<0):
        return result("unknown-horizon",veto=True)
    start=max(0,floor(raw_position_s*100)-1);stop=ceil((raw_position_s+hold_s+return_s+queue_age_s)*100)+1
    if stop-start>MAX_HOP_WINDOW_CS or stop>=plan.model.duration_cs:return result("end-or-horizon-limit",veto=True)
    earliest=plan.model.duration_cs;latest=0
    for t in range(start,stop+1):
        av=advance_range(plan.model,t,Interval(transport,transport),Interval(sparse,sparse))
        if av is None:return result("unsupported-advance-region",veto=True)
        earliest=min(earliest,t+av[0]);latest=max(latest,t+av[1])
    b=plan.barrier;i=bisect_right(b.ends,earliest)
    known=[dict(kind=k,source_cs=t,start_cs=a,stop_cs=z) for k,t,a,z in plan.events if z>=earliest and a<=latest][:16]
    next_event=min((dict(kind=k,source_cs=t,start_cs=a,stop_cs=z) for k,t,a,z in plan.events if a>latest),
        key=lambda e:e["start_cs"],default=None)
    if i<len(b.intervals) and b.intervals[i][0]<=latest:
        return result("known-protected-C-source",veto=True,cursor_horizon_cs=(earliest,latest),
                      protected_interval_cs=b.intervals[i],known_events=known,next_event=next_event,source_sha=plan.source_sha)
    return result("map-clear-real-cadence-unproven",veto=False,cursor_horizon_cs=(earliest,latest),
                  known_events=known,next_event=next_event,source_sha=plan.source_sha)
