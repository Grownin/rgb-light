"""Bounded palette-conserving run assignment for existing optional bulk.

The runtime still owns exact C/epoch/route/lease/dispatch authorization.
Pure calculation only. Up to FOUR existing colors and TWO simultaneous
cues; no unbounded permutation search and no new packet or optical authority.
"""
from collections import Counter
from itertools import combinations
from functools import lru_cache
from math import isfinite
from effect_candidates_0216 import Candidate,EffectPlan,enabled_ids,PRIORITY
from same_wire_effects_0220 import (Adaptation,choose as old_choose,candidate_fit as old_fit,
    rle,budgets,_target,_placement,current_alignment)
from inplace_draft_0217 import model_bytes
from spatial_dwell_025 import rgb

MAX_PALETTE=4
MAX_CUES=2

def _shape(base):
    if not isinstance(base,(list,tuple)) or len(base)!=200:return None
    if any(type(c) is not str for c in base):return None
    base=tuple(base);runs=rle(base);palette=tuple(sorted(set(base)))
    if not 2<=len(palette)<=MAX_PALETTE or model_bytes(base) is None:return None
    colors={c:i for i,c in enumerate(palette)}
    widths=tuple(w for w,c in runs);old=tuple(colors[c] for w,c in runs)
    values=tuple(rgb(c) for c in palette)
    if any(v is None for v in values):return None
    budget=tuple((sum(v),max(v),not any(v)) for v in values)
    allowed=tuple(tuple(i for i,b in enumerate(budget) if b==budget[j]) for j in old)
    return base,palette,widths,old,values,budget,allowed

def _dp(shape,event,pair,previous):
    base,palette,widths,old,values,budget,allowed=shape
    target=_target(event,base,pair)
    totals=tuple(target.count(c) for c in pair)
    if min(totals)<18:return None
    a,b=(palette.index(c) for c in pair)
    # Use exact integer scaled balanced recall, no float accumulation.
    # In every state keep the maximum weighted score; if its final recall
    # misses either fairness threshold, fail closed rather than overstate fit.
    all_mask=(1<<len(palette))-1
    start=0;hits=[]
    states={(-1,0):(0,0,0,())}
    prev_colors=None
    if (isinstance(previous,Adaptation) and previous.event_id==event.event_id and
        tuple(w for w,c in rle(previous.pixels))==widths and set(previous.pixels)==set(base)):
        prev_colors=tuple(palette.index(c) for w,c in rle(previous.pixels))
    for k,(width,o,opts) in enumerate(zip(widths,old,allowed)):
        end=start+width;block=target[start:end];start=end
        ha,hb=block.count(pair[0]),block.count(pair[1]);hits.append((ha,hb))
        gain={j:(ha*totals[1] if j==a else hb*totals[0] if j==b else 0) for j in opts}
        exact={j:width if tuple(sorted(values[j]))==tuple(sorted(values[o])) else 0 for j in opts}
        # Score, preference previous compatible layout (ties only),
        # channel permutation conservation, negative changed count/assignment.
        nxt={}
        for (last,mask),(score,continuity,conserve,path) in states.items():
            for j in opts:
                if j==last:continue
                key=(j,mask|(1<<j))
                rank=(score+gain[j],continuity+(width if prev_colors and prev_colors[k]==j else 0),
                      conserve+exact[j],path+(j,))
                oldrank=nxt.get(key)
                if oldrank is None or rank>oldrank:nxt[key]=rank
        if not nxt:return None
        states=nxt
    def recalls(path):
        return (sum(ha for (ha,hb),j in zip(hits,path) if j==a)/totals[0],
                sum(hb for (ha,hb),j in zip(hits,path) if j==b)/totals[1])
    original=sum(recalls(old))/2
    finals=[]
    for (last,mask),rank in states.items():
        path=rank[-1]
        if mask!=all_mask or path==old:continue
        rec=recalls(path);overlap=sum(rec)/2
        if min(rec)<.60 or overlap<.70 or overlap<original+.05:continue
        changes=sum(w for w,j,k in zip(widths,path,old) if j!=k)
        finals.append((overlap,min(rec),rank[1],rank[2],-changes,path))
    if not finals:return None
    path=max(finals)[-1]
    pixels=tuple(palette[j] for j,w in zip(path,widths) for _ in range(w))
    return _placement(event,base,(pair,pixels))

def _rank(event,shape,*,predecessor_ack=(),previous=None):
    if not isinstance(event,Candidate):return None,"invalid_candidate"
    if event.predecessor and (not isinstance(predecessor_ack,(set,tuple,list,frozenset)) or event.predecessor not in predecessor_ack):
        return None,"predecessor_unproven"
    if not 2<=len(event.geometry)<=6 or any(type(w) is not int or w<4 for w in event.geometry) or sum(event.geometry)!=200:
        return None,"cue_geometry"
    base,palette,widths,old,values,budget,allowed=shape
    if len(palette)==2:return old_fit(event,base,predecessor_ack=predecessor_ack,previous=previous)
    fits=[]
    for a,b in combinations(range(len(palette)),2):
        if budget[a]!=budget[b] or budget[a][2]:continue
        x=_dp(shape,event,(palette[a],palette[b]),previous)
        if x is not None:
            # Independent final invariants; no trust in optimizer output.
            p=x.pixels
            if (len(p)==200 and p!=base and set(p)==set(base) and
                tuple(w for w,c in rle(p))==widths and model_bytes(p)==model_bytes(base) and budgets(p)==budgets(base)):
                fits.append(x)
    if not fits:return None,"already_aligned" if current_alignment(event,base) else "no_meaningful_target_improvement"
    return max(fits,key=lambda x:(x.overlap,min(x.recall),isinstance(previous,Adaptation) and previous.pixels==x.pixels
        and previous.event_id==x.event_id,x.same_sorted_rgb,x.same_histogram,-x.changed_leds,x.proposed_sha)),"candidate_aligned"

@lru_cache(maxsize=128)
def _cached_rank(event,shape):
    # Immutable exact cue and exact packet shape, no live state or clock.
    # Only the no-predecessor/no-continuity calculation is cached.
    return _rank(event,shape)

def _fit(event,shape,*,predecessor_ack=(),previous=None):
    if isinstance(event,Candidate) and not event.predecessor and previous is None:
        return _cached_rank(event,shape)
    return _rank(event,shape,predecessor_ack=predecessor_ack,previous=previous)

def candidate_fit_bounded(event,base,*,predecessor_ack=(),previous=None):
    shape=_shape(base)
    if shape is None:return None,"outside_bounded_shape"
    return _fit(event,shape,predecessor_ack=predecessor_ack,previous=previous)

def choose_bounded(plan,position_s,base,*,enabled=(),predecessor_ack=(),previous=None):
    if not isinstance(plan,EffectPlan) or type(position_s) not in (int,float) or not isfinite(position_s):
        return None,"invalid_plan_position"
    on=enabled_ids(enabled)
    if not on:return None,"disabled"
    due=plan.candidates_at(position_s,on)
    if not due:return None,"no_current_cue"
    shape=_shape(base)
    if shape is None:return None,"outside_bounded_shape"
    if len(shape[1])==2:
        # Exactly preserve proven 0.2.21 fast two-color branch.
        return old_choose(plan,position_s,base,enabled=on,predecessor_ack=predecessor_ack,previous=previous)
    # Hard bounded compute on sender: rank current cues first by musical
    # priority, then stable position/id. Lower-ranked cues are deferred,
    # not an invented match. No queue or sender-side hold.
    due=sorted(due,key=lambda e:(PRIORITY.index(e.effect_id),e.start,e.event_id))[:MAX_CUES]
    fits=[x for e in due if (x:=_fit(e,shape,predecessor_ack=predecessor_ack,previous=previous)[0]) is not None]
    if not fits:return None,"no_eligible_alignment"
    best=max(a.overlap for a in fits)
    return max((a for a in fits if a.overlap>=best-.025),key=lambda a:(-PRIORITY.index(a.effect_id),
       isinstance(previous,Adaptation) and previous.event_id==a.event_id and previous.pixels==a.pixels,
       a.overlap,a.same_sorted_rgb,a.same_histogram,-a.changed_leds,a.event_id)),"candidate_aligned"
