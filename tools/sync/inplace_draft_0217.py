"""Virtual-only same-route candidate substitution; no device and no permit."""
from dataclasses import dataclass
from itertools import groupby
from collections import Counter
from spatial_dwell_025 import shape,rgb
from cadence_draft_0217 import digest

def run_count(p):return sum(1 for _ in groupby(p))
def signature(p):
    values=tuple(rgb(x) for x in p)
    if any(x is None for x in values):return None
    # Stronger than sum/peak and dark mask: exact sorted RGB components at
    # EVERY physical LED. No brightness, dark mask, or third hue injection.
    return tuple((sum(x),max(x),not any(x),tuple(sorted(x))) for x in values)

def expand(rle):
    if not isinstance(rle,(list,tuple)):return ()
    try:
        if any(type(n) is not int or n<1 or n>200 or rgb(c) is None for n,c in rle):return ()
        p=tuple(c for n,c in rle for _ in range(n))
        return p if len(p)==200 else ()
    except (TypeError,ValueError):return ()

def model_bytes(p):
    n=run_count(p)
    if len(p)!=200 or not 2<=n<=14:return None
    # Rust ideal::diy_upload: 7 bytes/run; 14 records per 100-byte frame.
    # Header frame count, frame data-length byte, mode/speed & finish shape.
    return (n,(n+13)//14,n*7+1,100*((n+13)//14))

@dataclass(frozen=True,slots=True)
class VirtualSwap:
    event_id:str
    effect_id:int
    runs:int
    original_sha:str
    proposed_sha:str
    pixels:tuple
    palette:tuple
    payload_shape:tuple
    virtual_only:bool=True
    optical_authority:bool=False

def proposal(candidate,base,intent):
    if len(base)!=200 or len(intent)!=200:return None,"missing_shape"
    s=shape(base)
    if s is None:return None,"base_not_approved_shape"
    n=run_count(base)
    if n not in range(2,7) or len(candidate.geometry)!=n:return None,"exact_runs"
    if any(type(w) is not int or w<4 for w in candidate.geometry) or sum(candidate.geometry)!=200:return None,"geometry"
    a,b=sorted(s.colors)
    if min(intent.count(a),intent.count(b))<18:return None,"pair_absent_in_intent"
    anchor=max((a,b),key=lambda c:(base.count(c),c==a))
    other=b if anchor==a else a
    palette=(other,anchor) if candidate.flip else (anchor,other)
    p=tuple(palette[i%2] for i,w in enumerate(candidate.geometry) for _ in range(w))
    if p==tuple(base):return None,"identical"
    if shape(p) is None or signature(base)!=signature(p) or model_bytes(base)!=model_bytes(p):
        return None,"digital_or_packet_budget"
    return VirtualSwap(candidate.event_id,candidate.effect_id,n,digest(base),digest(p),
                       p,(a,b),model_bytes(p)), "virtual_geometry_only"
