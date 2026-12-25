"""Retain a calculated C spatial motif across optional, already-due ticks.

Pure digital invariants, not an optical/transport safety certification.
An observed controller ACK starts a lease; a failed/stale write cannot.
No timing, packet transmission, loudness envelope, or instrument inference here.
"""
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import groupby
from math import isfinite

from send_policy import protected

LEDS=200
MEASURED_PAIR=frozenset(("#010102","#010201"))
LIMIT_S=.74
MIN_VISIBLE_S=.23
MAX_CONTINUATIONS=2
QUIET_SECTIONS=frozenset(("start","end","silence","drop"))
SPECIAL=("ai_gradient","ai_sparse","ai_lattice","ai_pair","ai_omit","ai_fifth","ai_trail",
         "ai_gap","ai_fade","ai_relight","ai_blackout","ai_cool_tail")

def number(n):
    return type(n) in (int,float) and isfinite(n)

@lru_cache(maxsize=128)
def rgb(code):
    if type(code) is not str or len(code)!=7 or code[0]!="#":return None
    try:out=tuple(bytes.fromhex(code[1:]))
    except ValueError:return None
    return out if len(out)==3 else None

def ink(a,b):
    x,y=rgb(a),rgb(b)
    return (x is not None and y is not None and x!=y and
            sum(x)<=7 and min(sum(x),sum(y))>0 and x==(y[0],y[2],y[1]))

def _blue(a):
    _,g,b=rgb(a)
    return b>g

def _signature(color):
    v=rgb(color)
    return tuple(sorted(v)) if v is not None and len(v)==3 else None

def _runs(seq):
    return sum(1 for _ in groupby(seq))

def ordinary(f):
    if type(f) is not dict:return False
    # Never lease a hit, dip, black mask, held/restored layer, or old
    # firmware transition. A same-colour quiet fill is not an extra effect.
    return (f.get("direct_fill") is True and f.get("ai_section") not in QUIET_SECTIONS
            and type(f.get("ai_section")) is str and not protected(f)
            and not any(k in f for k in SPECIAL)
            and all(number(f.get(k)) for k in ("kick_age","next_kick","ai_left","ai_age"))
            and f["kick_age"]>=42 and f["ai_age"]>=.52 and f["next_kick"]>=0 and f["ai_left"]>=0)

def deadline(f,generated):
    return generated+min(f["next_kick"]*.01,f["ai_left"])

def restore_reserve(fill):
    # Same reservation as Policy.deadline; never reduce it for geometry.
    return max(.075,1.8*fill+.025)+.018

@dataclass(frozen=True)
class Shape:
    blue: tuple
    colors: tuple
    runs: int
    def public(self):
        return dict(runs=self.runs, colors=list(self.colors),
                    palette="known-pair" if frozenset(self.colors)==MEASURED_PAIR else "existing-calculated")

def shape(pixels):
    if not isinstance(pixels,(tuple,list)) or len(pixels)!=LEDS:return None
    if any(type(c) is not str for c in pixels):return None
    keys=frozenset(pixels)
    if len(keys)!=2:return None
    a,b=sorted(keys)
    if not ink(a,b):return None
    nr=_runs(pixels)
    if not 2<=nr<=14:return None
    flags=tuple(_blue(c) for c in pixels)
    # Keep geometry broad and appreciable; no one-pixel alternating writes.
    n=sum(flags)
    if not 24<=n<=176 or any(sum(1 for _ in g)<4 for _,g in groupby(flags)):return None
    return Shape(flags,(a,b),nr)

def match_intent(fill,target):
    """Look for the other side of the already-calculated current tone."""
    if not isinstance(target,(tuple,list)) or len(target)!=LEDS:return None
    # Canonical B/G rotation, only usable if it already occurs in intent.
    if type(fill) is not str:return None
    c=rgb(fill)
    if c is None or len(c)!=3:return None
    r,g,b=c
    if g==b or not 1<=sum(c)<=7:return None
    other="#"+bytes((r,b,g)).hex()
    return other if target.count(other)>=18 and target.count(fill)>=18 else None

@dataclass(frozen=True)
class Lease:
    shape: Shape
    token: object
    section: str
    opened: float
    until: float
    ack: float
    continuations: int=0

    @classmethod
    def seed(cls,pixels,f,token,generated,ack,fill):
        if not ordinary(f) or not all(number(x) for x in (generated,ack,fill)) or not 0<fill<=.08:
            return None
        s=shape(pixels)
        if s is None:return None
        until=min(ack+LIMIT_S,deadline(f,generated)-restore_reserve(fill))
        return cls(s,token,f["ai_section"],ack,until,ack) if until-ack>=MIN_VISIBLE_S else None

    def plan(self, f, token, generated, now, fill_code, target, bulk, fill):
        if (not ordinary(f) or token!=self.token or f["ai_section"]!=self.section
                or not all(number(x) for x in (generated,now,fill))
                or not 0<=now-generated<=.12 or not 0<fill<=.08 or now<self.ack or type(fill_code) is not str):
            return None
        bound=min(self.until,deadline(f,generated)-restore_reserve(fill))
        if bound-now<.085:return None
        if _signature(fill_code)==_signature(self.shape.colors[0]):
            # Retain the already-ACKed bytes only when exact RGB multiset,
            # peak, sum and all-LED nonblack mask match the incoming fill.
            return ("hold",None)
        if self.continuations>=MAX_CONTINUATIONS or not number(bulk) or not 0<bulk<=.25:
            return None
        # Still leave a meaningful perceptual interval before the next
        # scheduled hit/section even if the transport consumes its budget.
        if bound-now<bulk+.11:return None
        other=match_intent(fill_code,target)
        if other is None:return None
        b,g=(fill_code,other) if _blue(fill_code) else (other,fill_code)
        return ("continuation",tuple(b if x else g for x in self.shape.blue))

    def advanced(self,pixels,ack):
        s=shape(pixels)
        if s is None or s.blue!=self.shape.blue or ack>=self.until:return None
        return replace(self,shape=s,ack=ack,continuations=self.continuations+1)
