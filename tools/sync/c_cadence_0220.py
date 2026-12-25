"""Runtime-adaptable original-C commit accounting (pure, no I/O).

This module is not a new sender and cannot prove counterfactual future ACKs.
It distinguishes an already approved original write from a route-changing
optional command, and only admits confirmed, current same-wire observations
to the ordinary lead estimator. Physical cadence remains actual evidence,
not proof that a different path would have identical ACK time.
"""
from dataclasses import dataclass
from collections import deque
from math import isfinite
from itertools import groupby
import re
from passive_timing_0214 import valid_receipt,identity
from send_policy import protected

UID=re.compile(r"[0-9a-f]{64}-[1-9][0-9]{0,11}\Z")
RGB=re.compile(r"#[0-9a-f]{6}\Z")
def finite(x):return type(x) in (int,float) and isfinite(x)
def runs(pixels):
    if type(pixels) not in (tuple,list) or len(pixels)!=200 or any(type(c) is not str or not RGB.fullmatch(c) for c in pixels):return None
    return tuple((sum(1 for _ in g),c) for c,g in groupby(pixels))
@dataclass(frozen=True,slots=True)
class Wire:
    route:str
    shape:tuple
    brightness:int
    @property
    def count(self):return len(self.shape)
    @property
    def pixels(self):return tuple(c for n,c in self.shape for _ in range(n))
def wire(route,pixels,brightness):
    if route not in ("fill","bulk") or type(brightness) is not int or not 0<=brightness<=100:return None
    shape=runs(pixels)
    if shape is None or route=="fill" and len(shape)!=1:return None
    return Wire(route,shape,brightness)

def valid_wire(value):
    if type(value) is not Wire or type(value.shape) is not tuple or not 1<=len(value.shape)<=200:return False
    if any(type(row) is not tuple or len(row)!=2 or type(row[0]) is not int or not 1<=row[0]<=200
           or type(row[1]) is not str or RGB.fullmatch(row[1]) is None for row in value.shape):return False
    if sum(n for n,_ in value.shape)!=200:return False
    return wire(value.route,value.pixels,value.brightness)==value

@dataclass(frozen=True,slots=True)
class Binding:
    uid:str
    epoch:int
    brightness:int
    device:str
    settings_sha:str
    session:str
    def valid(self):
        return (type(self.uid) is str and UID.fullmatch(self.uid) is not None and type(self.epoch) is int and self.epoch>=0
                and type(self.brightness) is int and 0<=self.brightness<=100 and identity(self.device)
                and identity(self.settings_sha) and type(self.session) is str and 0<len(self.session)<=64)
@dataclass(frozen=True,slots=True)
class Decision:
    kind:str
    ordinary_shape:bool
    ordinary_feedback:bool
    reason:str

def classify(original,actual,features,*,approved_same_wire=False):
    """Use the *already chosen* baseline command, never calculated intent.
    Old ordinary native/drum/blackout is outside this bulk/fill adapter.
    A changed payload on a protected frame can never be admitted.
    A route-changing effect may still be observed, but cannot become C lead
    evidence or a permit to send another command.
    """
    if not valid_wire(original) or not valid_wire(actual) or type(features) is not dict:
        return Decision("unknown",False,False,"missing-original-wire")
    if original.brightness!=actual.brightness:return Decision("unknown",False,False,"brightness")
    same_shape=original.route==actual.route and original.count==actual.count
    if original==actual:return Decision("ordinary",True,True,"exact-original")
    if protected(features):return Decision("protected-change",False,False,"protected-original-payload")
    if not same_shape:return Decision("route-changing",False,False,"route-or-run-count")
    if approved_same_wire is not True:return Decision("unapproved-overlay",True,False,"no-existing-overlay-authority")
    # Compare digital per-LED light budget and total dark mask. Geometry and
    # optical pair approval belongs to the distinct final same-wire gate;
    # do not claim any physically exact brightness from these integers.
    a,b=original.pixels,actual.pixels
    def budget(c):
        x=bytes.fromhex(c[1:]);return sum(x),max(x),c=="#000000"
    if tuple(map(budget,a))!=tuple(map(budget,b)):return Decision("changed-budget",True,False,"digital-light-budget")
    return Decision("same-wire",True,True,"already-approved-same-route")

class Lead:
    """State of the existing ordinary C EWMA, not a counterfactual estimator.
    No extrapolation across skipped/route-changing dispatch. The continuity
    flag is deliberately false thereafter: later valid ordinary evidence does
    not reconstruct the missing baseline trajectory.
    """
    def __init__(self,transport=0.,sparse=0.):
        if not all(finite(x) and x>=0 for x in (transport,sparse)):raise ValueError("invalid lead")
        self.transport=transport;self.sparse=sparse
        self.continuity=True;self.observed=0;self.rejected=0
    def invalidate(self):
        self.continuity=False;self.rejected+=1
    def observe(self,decision,duration,features,*,stride=1,confirmed=False):
        if type(decision) is not Decision or confirmed is not True or not decision.ordinary_feedback or not finite(duration) or not 0<duration<=30:
            self.invalidate();return False
        if type(stride) is not int or stride<1 or type(features) is not dict:
            self.invalidate();return False
        if stride>1:self.sparse=duration if not self.sparse else .7*self.sparse+.3*duration
        elif "ai_trail" not in features and "ai_fifth" not in features:
            self.transport=duration if not self.transport else .8*self.transport+.2*duration
        self.observed+=1
        return True

class OrdinaryReceipts:
    """Pure validated receipt stream, one binding per actual epoch/setting.
    A same-route receipt is an actual measurement, not independent exact
    cadence; no synthetic ACK or authority to dispatch any additional write.
    """
    def __init__(self,binding):
        if type(binding) is not Binding or not binding.valid():raise ValueError("invalid identity")
        self.binding=binding;self.last=None;self.samples=deque(maxlen=256);self.lead=Lead()
    def observe(self,original_wire,wire_shape,features,*,binding,sent,ack,receipt,stride=1,confirmed=False,current=False,approved_same_wire=False):
        if (binding!=self.binding or current is not True or confirmed is not True
                or not valid_wire(wire_shape) or not valid_receipt(receipt,self.binding.device)
                or not finite(sent) or not finite(ack) or not 0<=sent<ack or ack-sent>30):
            self.lead.invalidate();return False
        stream=(receipt["link"],receipt["generation"])
        if self.last is not None:
            old,after,old_ack=self.last
            if stream!=old or receipt["before"]!=after or sent<old_ack:
                self.lead.invalidate()
                # A gap/reconnect is unknown, never establish continuity.
                self.last=(stream,receipt["after"],ack)
                return False
        self.last=(stream,receipt["after"],ack)
        decision=classify(original_wire,wire_shape,features,approved_same_wire=approved_same_wire)
        if not self.lead.observe(decision,ack-sent,features,stride=stride,confirmed=True):return False
        self.samples.append((wire_shape.route,wire_shape.count,wire_shape.brightness,ack-sent,ack))
        return True
    def snapshot(self):
        return dict(transport_s=self.lead.transport,sparse_s=self.lead.sparse,observed=self.lead.observed,
                    rejected=self.lead.rejected,actual_stream_continuous=self.lead.continuity,
                    exact_counterfactual_authority=False,extra_write_authority=False)


@dataclass(frozen=True,slots=True)
class Barrier:
    uid:str
    sensitivity:int
    duration_cs:int
    intervals:tuple
    ends:tuple
    starts:tuple

def protected_barrier(frozen,*,structural_only=False,edges_only=False):
    """Build an immutable *veto-only* horizon from actual in-memory C Freeze.
    No inference of ordinary dispatch, and no positive permission for writes.
    Include all known original score/native/structural events and section
    boundaries conservatively. Missing or invalid data stays unknown.
    """
    from early_spatial_026 import Freeze,MAX_CUES
    if not isinstance(frozen,Freeze) or type(frozen.uid) is not str or UID.fullmatch(frozen.uid) is None or type(frozen.duration) is not int or frozen.duration<=0:return None
    if len(frozen.blocked)>MAX_CUES or len(frozen.sections)>4096:return None
    raw=list(frozen.blocked)
    if any(type(pair) is not tuple or len(pair)!=2 or any(type(v) is not int for v in pair) for pair in raw):return None
    if structural_only:
        # Freeze emits each exact kick post-release interval first. Remove
        # only one occurrence per known kick, preserving any independently
        # listed coincident structural/native interval. Existing next-kick
        # gate still handles these beats; this is an additional veto only.
        from collections import Counter
        beats=Counter((t,t+42) for t in frozen.kicks)
        rest=[]
        for row in raw:
            if beats.get(row,0):beats[row]-=1
            else:rest.append(row)
        raw=rest
    for row in frozen.sections:
        if type(row) is not tuple or len(row)!=3 or type(row[0]) is not int:return None
        raw.append((row[0]-8,row[0]+42))
    if any(type(pair) is not tuple or len(pair)!=2 or any(type(v) is not int for v in pair) for pair in raw):return None
    if edges_only:
        # This supplementary guard targets starts/ends of long context
        # intervals, not wholesale suppression inside a musical part.
        # Actual mandatory/current-frame tests still protect all native/old
        # effects. No authority is derived from an interval interior.
        raw=[q for a,b in raw for q in (((a,min(a+42,b)),(max(a,b-42),b)) if b-a>200 else ((a,b),))]
    merged=[]
    for pair in sorted(raw):
        lo,hi=max(0,pair[0]),min(frozen.duration,pair[1])
        if hi<=lo:continue
        if merged and lo<=merged[-1][1]:merged[-1]=(merged[-1][0],max(hi,merged[-1][1]))
        else:merged.append((lo,hi))
    return Barrier(frozen.uid,frozen.sensitivity,frozen.duration,tuple(merged),tuple(x[1] for x in merged),
                   tuple(sorted(set(max(0,a) for a,b in raw if a<b and 0<=max(0,a)<frozen.duration))))

def horizon(barrier,uid,sensitivity,cursor_cs,budget_cs,*,future_only=False):
    """Conservative known-map veto. 'clear' is NOT an ordinary dispatch
    witness: status, dedup, queue replacement and future ACK still unknown.
    """
    from bisect import bisect_right
    if (type(barrier) is not Barrier or barrier.uid!=uid or barrier.sensitivity!=sensitivity
            or type(cursor_cs) is not int or type(budget_cs) is not int or not 0<=cursor_cs<barrier.duration_cs
            or budget_cs<=0 or cursor_cs+budget_cs>barrier.duration_cs):
        return dict(veto=True,reason="unknown-or-end",cadence_authority=False)
    if future_only:
        # Guard only the next known onset, not an enclosing long context.
        # This is a weaker veto, and existing current-frame protection
        # remains responsible for currently active C/native states.
        j=bisect_right(barrier.starts,cursor_cs)
        if j<len(barrier.starts) and barrier.starts[j]<cursor_cs+budget_cs:
            return dict(veto=True,reason="known-C-protected",interval_cs=(barrier.starts[j],barrier.starts[j]),cadence_authority=False)
        return dict(veto=False,reason="map-clear-cadence-unproven",cadence_authority=False)
    i=bisect_right(barrier.ends,cursor_cs)
    if i<len(barrier.intervals) and barrier.intervals[i][0]<cursor_cs+budget_cs:
        return dict(veto=True,reason="known-C-protected",interval_cs=barrier.intervals[i],cadence_authority=False)
    return dict(veto=False,reason="map-clear-cadence-unproven",cadence_authority=False)

def lease_cutoff(*,until,opened,generated,now,cursor_cs,edge_cs,fill_s,advance_ms,previous=None):
    """Veto-only upper bound for an already-existing lease, not a return
    command/clock witness. Stick to the earliest cut; never extend a lease.
    Existing dispatcher is responsible for original return/protected writes.
    """
    from spatial_dwell_025 import restore_reserve,MIN_VISIBLE_S
    if not all(finite(x) for x in (until,opened,generated,now,fill_s,advance_ms)):
        return None
    if (type(cursor_cs) is not int or type(edge_cs) is not int or edge_cs<=cursor_cs
            or not 0<fill_s<=.08 or not opened<=now or not generated<=now
            or advance_ms<0):return None
    edge=generated+(edge_cs-cursor_cs)/100
    cut=min(until,edge-restore_reserve(fill_s)-max(.04,advance_ms/1000))
    if previous is not None:
        if not finite(previous):return None
        cut=min(cut,previous)
    if cut-opened<MIN_VISIBLE_S:return None
    return cut

@dataclass(frozen=True,slots=True)
class GuardResult:
    proposal:tuple|None
    reason:str
    cutoff_s:float|None=None
    cadence_authority:bool=False

class StrictLeaseGuard:
    """Optional original-priority guard over an already approved Lease.plan.
    Only subtracts optional holds/continuations; never schedules a new packet,
    extends a lease, suppresses an original ordinary fill, or authorizes a
    future C cadence. This is explicit opt-in draft, not a proof of physical
    timing. No unknown map claim: caller retains legacy behavior and records
    unavailable diagnostic when a valid barrier/current identity is missing.
    """
    def __init__(self):
        self.key=None;self.cut=None
    def clear(self):
        self.key=self.cut=None
    def evaluate(self,lease,barrier,features,token,generated,now,fill_code,target,bulk,fill,*,uid,sensitivity,current):
        from math import ceil
        from dataclasses import replace
        from spatial_dwell_025 import Lease,restore_reserve,MIN_VISIBLE_S
        if type(lease) is not Lease:return GuardResult(None,"invalid-lease")
        proposed=lease.plan(features,token,generated,now,fill_code,target,bulk,fill)
        if proposed is None:return GuardResult(None,"legacy-veto")
        if (current is not True or type(barrier) is not Barrier or uid!=barrier.uid
                or sensitivity!=barrier.sensitivity):
            self.clear()
            return GuardResult(proposed,"strict-unavailable-no-new-authority")
        pos=features.get("position");advance=features.get("advance")
        if not finite(pos) or not finite(advance) or advance<0:
            self.clear();return GuardResult(proposed,"strict-unavailable-no-new-authority")
        cursor=round(pos*100)+round(advance/10);kind=proposed[0]
        key=(token,lease.opened)
        if key!=self.key:self.key=key;self.cut=None
        if kind=="hold":
            # Suppression of a due original fill can influence cadence for
            # seconds after lease ends; preserve it only near a known upcoming
            # structural cue using the legacy 2.5s caution horizon.
            hold_guard=horizon(barrier,uid,sensitivity,cursor,250,future_only=True)
            if hold_guard.get("reason")=="known-C-protected":
                return GuardResult(None,"preserve-due-original-fill")
        budget=ceil(100*(max(0.,lease.until-now)+restore_reserve(fill)+max(0.,now-generated)+max(.04,advance/1000)))
        risk=horizon(barrier,uid,sensitivity,cursor,budget,future_only=True)
        if risk.get("reason")=="known-C-protected":
            cutoff=lease_cutoff(until=lease.until,opened=lease.opened,generated=generated,now=now,
                cursor_cs=cursor,edge_cs=risk["interval_cs"][0],fill_s=fill,advance_ms=advance,previous=self.cut)
            self.cut=cutoff if cutoff is not None else now
        if self.cut is not None:
            clipped=replace(lease,until=min(lease.until,self.cut))
            retry=clipped.plan(features,token,generated,now,fill_code,target,bulk,fill)
            if retry is not None and retry[0]=="continuation" and (not finite(bulk) or clipped.until-now<bulk+MIN_VISIBLE_S):retry=None
            if retry is not None and retry[0]=="hold" and clipped.until-now<.18:retry=None
            return GuardResult(retry,"truncated-retain" if retry is not None else "truncated-veto",clipped.until)
        return GuardResult(proposed,"legacy-retain-cadence-unproven")

class StrictBarrierWorker:
    """Bounded, one replaceable in-memory source-plan compilation.
    No disk, no audio, no controller. Source producer is never blocked by
    compiling structural intervals; stale results cannot be published.
    """
    def __init__(self):
        from threading import Condition,Thread
        self.cv=Condition();self.key=None;self.pending=None;self.result=None;self.closed=False
        self.worker=Thread(target=self._run,name="rgb-strict-c-barrier",daemon=True);self.worker.start()
    def submit(self,key,frozen):
        with self.cv:
            if self.closed:return
            self.key=key;self.pending=(key,frozen);self.result=None;self.cv.notify()
    def current(self,key):
        with self.cv:
            return self.result[1] if self.result is not None and self.result[0]==key else None
    def status(self,key):
        with self.cv:
            if self.closed or key!=self.key:return "unavailable"
            if self.result is None:return "loading"
            return "ready" if self.result[0]==key and self.result[1] is not None else "unsupported"
    def close(self):
        with self.cv:
            self.closed=True;self.pending=None;self.result=None;self.cv.notify()
        self.worker.join(timeout=.15)
    def _run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.closed or self.pending is not None)
                if self.closed:return
                key,frozen=self.pending;self.pending=None
            try:result=protected_barrier(frozen,structural_only=True,edges_only=True)
            except (AttributeError,TypeError,ValueError,OverflowError):result=None
            with self.cv:
                if not self.closed and key==self.key:self.result=(key,result)
