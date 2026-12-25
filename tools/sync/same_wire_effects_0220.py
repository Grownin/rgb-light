"""Optional color arrangement in a packet the baseline already selected.

Never creates a packet, changes schedule, or authorizes transport. Each pixel
retains sum/peak/black mask, existing colors and exact run boundaries remain.
The caller owns trust in C/6s, protection, actual route and natural dwell.
"""
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby, combinations
from collections import Counter
from math import isfinite
from effect_candidates_0216 import EffectPlan, Candidate, enabled_ids, PRIORITY
from inplace_draft_0217 import model_bytes, digest
from spatial_dwell_025 import rgb

def rle(p):
    return tuple((sum(1 for _ in g),c) for c,g in groupby(p))

def budgets(p):
    v=tuple(rgb(c) for c in p)
    if any(x is None for x in v):return None
    return tuple((sum(x),max(x),not any(x)) for x in v)

def scope(p,pair):
    # Digital palette/geometry is not an optical observation. The portable
    # build ships no personal device or room calibration.
    return "unobserved_palette"

@dataclass(frozen=True,slots=True)
class Adaptation:
    effect_id:int
    event_id:str
    geometry:tuple
    pair:tuple
    palette:tuple
    original_sha:str
    proposed_sha:str
    pixels:tuple
    overlap:float
    baseline_overlap:float
    recall:tuple
    baseline_recall:tuple
    changed_leds:int
    exact_intent:bool
    label:str
    optical_scope:str
    cue_end:float
    section_key:tuple
    same_histogram:bool
    same_sorted_rgb:bool
    optical_authority:bool=False
    transport_authority:bool=False
    @property
    def runs(self):return len(self.geometry)

@lru_cache(maxsize=128)
def _variants(base):
    parts=rle(base);geometry=tuple(n for n,c in parts);original=tuple(c for n,c in parts)
    if len(base)!=200 or model_bytes(base) is None or budgets(base) is None:return ()
    palette=tuple(sorted(set(base)));b=budgets(base);options=[]
    for a,c in combinations(palette,2):
        if budgets((a,))!=budgets((c,)) or budgets((a,))[0][2]:continue
        # Restrict to one same-budget pair at a time: existing third colors
        # (including black) remain exactly where they are.
        def walk(i,prefix):
            if i==len(original):
                if tuple(prefix)==original or set(prefix)!=set(original):return
                new=tuple(x for w,x in zip(geometry,prefix) for _ in range(w))
                if budgets(new)!=b or model_bytes(new)!=model_bytes(base):return
                if tuple(n for n,x in rle(new))!=geometry:return
                options.append(((a,c),new))
                return
            choices=(a,c) if original[i] in (a,c) else (original[i],)
            for x in choices:
                if prefix and prefix[-1]==x:continue
                walk(i+1,(*prefix,x))
        walk(0,())
    return tuple(options)

def _target(event,base,pair):
    a,b=pair
    anchor=max(pair,key=lambda c:(base.count(c),c==a))
    other=b if anchor==a else a
    colors=(other,anchor) if event.flip else (anchor,other)
    return tuple(colors[i%2] for i,w in enumerate(event.geometry) for _ in range(w))

def _recall(target,pixels,pair):
    return tuple(sum(x==c and y==c for x,y in zip(target,pixels))/target.count(c) for c in pair)

def _placement(event,base,variant):
    pair,pixels=variant
    target=_target(event,base,pair)
    if any(target.count(c)<18 for c in pair):return None
    before,after=_recall(target,base,pair),_recall(target,pixels,pair)
    old,new=sum(before)/2,sum(after)/2
    if min(after)<.60 or new<.70 or new<old+.05:return None
    exact=target==pixels
    return Adaptation(event.effect_id,event.event_id,tuple(n for n,c in rle(base)),pair,tuple(sorted(set(base))),
                      digest(base),digest(pixels),pixels,new,old,after,before,
                      sum(x!=y for x,y in zip(base,pixels)),exact,
                      "exact_geometry" if exact else "adaptive_color_approximation",scope(pixels,pair),
                      event.end,event.section.key,Counter(base)==Counter(pixels),
                      all(tuple(sorted(rgb(x)))==tuple(sorted(rgb(y))) for x,y in zip(base,pixels)))

def current_alignment(event,base):
    """Already-present layout, without an extra command; diagnostic only."""
    if not isinstance(event,Candidate) or not isinstance(base,(list,tuple)) or len(base)!=200:
        return None
    if any(type(x) is not str or rgb(x) is None for x in base):return None
    if not 2<=len(event.geometry)<=6 or any(type(w) is not int or w<4 for w in event.geometry) or sum(event.geometry)!=200:return None
    scores=[]
    for pair in combinations(sorted(set(base)),2):
        if budgets((pair[0],))!=budgets((pair[1],)) or budgets((pair[0],))[0][2]:continue
        target=_target(event,base,pair)
        if any(target.count(c)<18 for c in pair):continue
        recalls=_recall(target,base,pair);overlap=sum(recalls)/2
        if overlap>=.70 and min(recalls)>=.60:scores.append((overlap,recalls,pair,target==tuple(base)))
    if not scores:return None
    overlap,recalls,pair,exact=max(scores)
    return dict(overlap=overlap,recall=recalls,pair=pair,exact_intent=exact,scope=scope(base,pair),
                label="existing_pattern_aligned",optical_authority=False,transport_authority=False)

def candidate_fit(event,base,*,predecessor_ack=(),previous=None):
    """Best eligible geometry for one already active, verified musical cue."""
    if not isinstance(event,Candidate):return None,"invalid_candidate"
    if event.predecessor and (not isinstance(predecessor_ack,(set,tuple,list,frozenset)) or event.predecessor not in predecessor_ack):
        return None,"predecessor_unproven"
    if not 2<=len(event.geometry)<=6 or any(type(w) is not int or w<4 for w in event.geometry) or sum(event.geometry)!=200:
        return None,"cue_geometry"
    if not isinstance(base,(list,tuple)) or len(base)!=200 or any(type(x) is not str or rgb(x) is None for x in base):
        return None,"invalid_base"
    base=tuple(base)
    variants=_variants(base)
    if not variants:return None,"already_aligned" if current_alignment(event,base) else "no_equal_wire_permutation"
    # Keep previous pattern only when the exact same cue and packet geometry
    # still pass the current score and physical budget; no extra send or hold.
    def rank(a):
        continuity=(isinstance(previous,Adaptation) and previous.event_id==a.event_id and previous.pixels==a.pixels)
        return (round(a.overlap,9),round(min(a.recall),9),continuity,a.same_sorted_rgb,a.same_histogram,-a.changed_leds,a.pair,a.proposed_sha)
    choices=tuple(x for v in variants if (x:=_placement(event,base,v)) is not None)
    return (max(choices,key=rank),"candidate_aligned") if choices else (None,"already_aligned" if current_alignment(event,base) else "no_meaningful_target_improvement")

def choose(plan,position_s,base,*,enabled=(),predecessor_ack=(),previous=None):
    """Rank current verified plan candidates. All 25 remain off by default."""
    if not isinstance(plan,EffectPlan) or type(position_s) not in (int,float) or not isfinite(position_s):
        return None,"invalid_plan_position"
    on=enabled_ids(enabled)
    if not on:return None,"disabled"
    due=plan.candidates_at(position_s,on)
    if not due:return None,"no_current_cue"
    fits=[x for e in due if (x:=candidate_fit(e,base,predecessor_ack=predecessor_ack,previous=previous)[0]) is not None]
    if not fits:return None,"no_eligible_alignment"
    # First choose musical priority among comparable scores; do not replace
    # a stronger fit with a much weaker one only because it has priority.
    best=max(a.overlap for a in fits)
    near=(a for a in fits if a.overlap>=best-.025)
    result=max(near,key=lambda a:(-PRIORITY.index(a.effect_id),
               isinstance(previous,Adaptation) and previous.event_id==a.event_id and previous.pixels==a.pixels,
               a.overlap,a.same_sorted_rgb,a.same_histogram,-a.changed_leds,a.event_id))
    return result,"candidate_aligned"

def hold_report(*,natural_hold_s,cue_remaining_s,c_slack_s):
    """Describe overlap vs already-scheduled hold. Unknown C is advisory only.

    Cue expiry is not a requested return command: after expiry the tail
    remains attributable only to old baseline traffic. C deadline cannot
    be overrun. Caller checks exact future baseline dispatch/section.
    """
    valid=lambda v:type(v) in (int,float) and isfinite(v) and v>=0
    if not valid(natural_hold_s) or not valid(cue_remaining_s):
        return None
    if c_slack_s is not None and not valid(c_slack_s):return None
    overlap=min(natural_hold_s,cue_remaining_s)
    tail=max(0.,natural_hold_s-cue_remaining_s)
    c_ok=c_slack_s is not None and natural_hold_s<=c_slack_s
    thresholds=[ms for ms in (230,350,450,500) if overlap*1000>=ms-1e-8]
    return dict(overlap_s=overlap,tail_s=tail,c_deadline_ok=c_ok,
                advisory_threshold_ms=thresholds if c_slack_s is None else [],
                threshold_ms=thresholds if c_ok else [],optical_authority=False,transport_authority=False)
