"""Pure VIRTUAL baseline ledger & independently clocked reservation model.

This is NOT a runtime Cadence witness, driver, or sender. No device data is
accepted and no existing engine scheduling state is changed.
"""
from dataclasses import dataclass
from bisect import bisect_right
from hashlib import sha256
import json

def digest(x):
    return sha256(json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def micros(x):
    return type(x) is int and x>=0

@dataclass(frozen=True,slots=True)
class Profile:
    uid:str
    radio:str
    config_sha:str
    maps_sha:str
    code_sha:str
    duration_us:int
    virtual_only:bool=True
@dataclass(frozen=True,slots=True)
class Call:
    start:int
    ack:int
    endpoint:str
    payload_sha:str
    uniform:tuple|None=None # exact prior fill args, not optical proof
    @property
    def key(self):
        return (self.start,self.ack,self.endpoint,self.payload_sha,self.uniform)
@dataclass(frozen=True,slots=True)
class Baseline:
    profile:Profile
    calls:tuple
    raw_sha:str
    source_sha:str
    protected_sha:str
    @property
    def digest(self):
        return digest([self.profile.uid,self.profile.radio,self.profile.config_sha,
                       self.profile.maps_sha,self.profile.code_sha,self.profile.duration_us,
                       self.raw_sha,self.source_sha,self.protected_sha,[c.key for c in self.calls]])

@dataclass(frozen=True,slots=True)
class Fit:
    profile:Profile
    baseline_sha:str
    event_id:str
    position_ms:int
    entry_send:int
    entry_ack:int
    return_send:int
    return_ack:int
    guard_until:int
    gap_end:int
    runs:int
    restore_sha:str
    candidate_output_sha:str
    virtual_only:bool=True

def valid(b,p):
    if type(b) is not Baseline or type(p) is not Profile or b.profile!=p or p.virtual_only is not True:return False
    if p.radio not in ("nominal","conservative") or not micros(p.duration_us) or not p.duration_us:return False
    hashes=(p.config_sha,p.maps_sha,p.code_sha,b.raw_sha,b.source_sha,b.protected_sha)
    if any(type(h) is not str or len(h)!=64 or any(c not in '0123456789abcdef' for c in h) for h in hashes):return False
    prev=0
    for c in b.calls:
        if type(c) is not Call or not micros(c.start) or not micros(c.ack) or c.start<prev or c.ack<c.start:return False
        if c.endpoint not in ("status","diy","diy_fill","diy_upload","scene_effect","color"):return False
        prev=c.ack
    return bool(b.calls)

def cost(radio,kind,at):
    us={"bulk":206400,"restore":42600}[kind]
    if radio=="conservative":return round(us*1.25)+(21000 if (at//700000)%5==2 else 0)
    if radio!="nominal":raise ValueError("profile unsupported")
    return us

def candidate_fit(b,p,*,event_id,position_ms,entry_send,score_deadline,runs,output_sha,hold_us=500000,validated=False):
    """Fit across complete future baseline call ledger, not just kicks.

    Exact same model schedule with insertion on an independent virtual queue.
    Does not assert access to current live state or authorize sending. The
    external caller must validate profile/score/geometry/route before fitting.
    """
    if not valid(b,p) or validated is not True or not micros(entry_send) or not micros(score_deadline) or not micros(position_ms):return None
    if type(runs) is not int or runs not in (2,3,6) or not 230000<=hold_us<=740000:return None
    if type(output_sha) is not str or len(output_sha)!=64:return None
    i=bisect_right(b.calls,entry_send,key=lambda c:c.start)-1
    if i<0 or i+1>=len(b.calls):return None
    last=b.calls[i]
    if last.ack>entry_send:return None
    # status is read-only, but all calls are occupied writer time. DIY state
    # is not a proven uniform baseline; native effects also excluded.
    while last.endpoint=="status" and i>0:
        i-=1;last=b.calls[i]
    if last.endpoint!="diy_fill" or last.uniform is None:return None
    # exact baseline fill color, brightness, LED count (no zero/off route).
    color,bri,leds=last.uniform
    if color in ("000000","#000000") or bri not in (2,3) or leds!=200:return None
    j=bisect_right(b.calls,entry_send,key=lambda c:c.start)
    if j>=len(b.calls):return None
    end=min(b.calls[j].start,score_deadline,p.duration_us)
    # Keep existing scheduler minimum plus ACK-observed hold/restore.
    if end-entry_send<1100000:return None
    ea=entry_send+cost(p.radio,"bulk",entry_send)
    rs=ea+hold_us;ra=rs+cost(p.radio,"restore",rs)
    # Separately reserve original _policy_ restoration bound, not merely
    # simulated nominal direct fill. Historical held return unverified.
    reserve=158000 if p.radio=="nominal" else 199000
    guard=max(ra+18000,rs+reserve)
    if guard>=end:return None
    return Fit(p,b.digest,event_id,position_ms,entry_send,ea,rs,ra,guard,end,runs,last.payload_sha,output_sha)

def replay(b,p,fits):
    """Replay a virtual independent lane. Compare complete baseline call keys.

    Model proof conditional on immutable baseline producer, not actual Engine
    feedback isolation. Every accepted optional pair fits idle radio time.
    """
    if not valid(b,p):return None
    timeline=[(c.start,c.ack,"baseline",c.key) for c in b.calls]
    for f in fits:
        if type(f) is not Fit or f.profile!=p or f.baseline_sha!=b.digest or f.virtual_only is not True:return None
        # Revalidate all arithmetic/restore hash, not forged Fit.
        actual=candidate_fit(b,p,event_id=f.event_id,position_ms=f.position_ms,
              entry_send=f.entry_send,score_deadline=f.gap_end,runs=f.runs,
              output_sha=f.candidate_output_sha,hold_us=f.return_send-f.entry_ack,validated=True)
        if actual!=f:return None
        timeline.append((f.entry_send,f.entry_ack,"optional",f.candidate_output_sha))
        timeline.append((f.return_send,f.return_ack,"restore",f.restore_sha))
    timeline.sort()
    prev=0
    for start,ack,_,_ in timeline:
        if start<prev:return None
        prev=ack
    # For this model, protect the full optional hold+guard too, not just TX.
    leases=sorted((f.entry_send,f.guard_until) for f in fits)
    if any(a[1]>b[0] for a,b in zip(leases,leases[1:])):return None
    observed=tuple(row[3] for row in timeline if row[2]=="baseline")
    expected=tuple(c.key for c in b.calls)
    return {"virtual_only":True,"baseline_sha":b.digest,"original_calls":len(expected),
        "exact_all_baseline_calls":observed==expected,"baseline_call_sha":digest(expected),
        "baseline_replayed_sha":digest(observed),"insertions":len(fits),
        "protected_payload_and_us_preserved":observed==expected,
        "ack_hold_us":sum(f.return_send-f.entry_ack for f in fits),
        "live_cadence_witness":False}
