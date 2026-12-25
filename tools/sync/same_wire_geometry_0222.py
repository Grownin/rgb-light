"""Experimental bounded geometry-only candidate alignment.

No runtime integration, no optical/transport authority. Fixed existing run
color order, exact palette and global color histogram, per-LED RGB class
(sum, peak, dark), exact total LED count and post-coalescing run count.
Two boundaries move together by at most 12 LEDs each. The old route/
dispatch/protection/lease remain the caller's independent responsibility.
"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations,accumulate
from math import isfinite
from effect_candidates_0216 import EffectPlan,Candidate,PRIORITY,enabled_ids
from same_wire_effects_0220 import rle,budgets,_target,_recall,scope
from inplace_draft_0217 import model_bytes,digest
from spatial_dwell_025 import rgb

MAX_MOVE=12
MAX_CUES=2
MAX_PALETTE=4
@dataclass(frozen=True,slots=True)
class GeometryAdaptation:
    effect_id:int
    event_id:str
    old_geometry:tuple
    new_geometry:tuple
    pixels:tuple
    pair:tuple
    palette:tuple
    original_sha:str
    proposed_sha:str
    overlap:float
    baseline_overlap:float
    recall:tuple
    baseline_recall:tuple
    moves:tuple
    cue_end:float
    section_key:tuple
    label:str
    optical_scope:str
    optical_authority:bool=False
    transport_authority:bool=False

@lru_cache(maxsize=128)
def _prepare(base):
    parts=rle(base);widths=tuple(w for w,c in parts);colors=tuple(c for w,c in parts)
    palette=tuple(sorted(set(base)))
    if not 2<=len(palette)<=MAX_PALETTE or not 3<=len(parts)<=14 or model_bytes(base) is None:return None
    if any(rgb(c) is None for c in palette):return None
    vals={c:rgb(c) for c in palette}
    cls={c:(sum(v),max(v),not any(v)) for c,v in vals.items()}
    ends=tuple(accumulate(widths))[:-1]
    # Existing tiny runs are not split or deleted; ordinary runs retain
    # >=4 LEDs as in the compact candidate geometry contract.
    minima=tuple(min(w,4) for w in widths)
    groups={}
    for i,(a,b) in enumerate(zip(colors,colors[1:])):
        if cls[a]!=cls[b] or cls[a][2]:continue
        key=tuple(sorted((a,b)))
        lo=-min(MAX_MOVE,widths[i]-minima[i])
        hi=min(MAX_MOVE,widths[i+1]-minima[i+1])
        if lo==hi:continue
        groups.setdefault(key,[]).append((i,a,b,lo,hi))
    return widths,colors,palette,ends,minima,tuple((k,tuple(g)) for k,g in groups.items())

def _prefix(target,c):
    out=[0]
    for x in target:out.append(out[-1]+(x==c))
    return out

def _candidate(event,base):
    data=_prepare(base)
    if data is None:return None,"outside_geometry_shape"
    widths,colors,palette,ends,minima,groups=data
    if not any(len(g)>1 for _,g in groups):return None,"no_histogram_preserving_boundary_pair"
    best=None
    # Pair can be any existing same-class color pair that occurs at two
    # compatible boundaries. No color identities may be re-assigned.
    for pair,group in groups:
        if len(group)<2:continue
        target=_target(event,base,pair)
        ta,tb=target.count(pair[0]),target.count(pair[1])
        if min(ta,tb)<18:continue
        pa,pb=_prefix(target,pair[0]),_prefix(target,pair[1])
        orig_a=sum(x==y==pair[0] for x,y in zip(target,base))
        orig_b=sum(x==y==pair[1] for x,y in zip(target,base))
        old=(orig_a/ta+orig_b/tb)/2
        moves={}
        for i,a,b,lo,hi in group:
            pos=ends[i]
            for d in range(lo,hi+1):
                if not d:continue
                l,r=(pos,pos+d) if d>0 else (pos+d,pos)
                aa,bb=pa[r]-pa[l],pb[r]-pb[l]
                # Positive shifts replace right-color pixels by left.
                left_is_a=(a==pair[0]);add_a=left_is_a==(d>0)
                moves[i,d]=(aa if add_a else -aa,-bb if add_a else bb)
        for (i,a,b,lo,hi),(j,c,e,jlo,jhi) in combinations(group,2):
            sign=-1 if a==c else 1
            for d in range(lo,hi+1):
                if not d:continue
                q=sign*d
                if not jlo<=q<=jhi:continue
                # Adjacent boundaries may approach one another; kick only
                # impossible widths. Nonadjacent moves are individually safe.
                if j==i+1 and widths[j]+q-d<minima[j]:continue
                da,db=moves[i,d];ea,eb=moves[j,q]
                ra=(orig_a+da+ea)/ta;rb=(orig_b+db+eb)/tb
                if min(ra,rb)<.60:continue
                score=(ra+rb)/2
                if score<.70 or score<old+.05:continue
                rank=(score,min(ra,rb),-abs(d)-abs(q),-i,-j,d,q,pair)
                if best is None or rank>best[0]:
                    best=(rank,i,j,d,q,pair,target,(orig_a/ta,orig_b/tb),(ra,rb),old)
    if best is None:return None,"no_meaningful_geometry_improvement"
    rank,i,j,d,q,pair,target,before,after,old=best
    new_ends=list(ends);new_ends[i]+=d;new_ends[j]+=q
    new_widths=tuple(b-a for a,b in zip((0,*new_ends),(*new_ends,200)))
    if any(w<m for w,m in zip(new_widths,minima)):return None,"invalid_final_geometry"
    out=tuple(c for w,c in zip(new_widths,colors) for _ in range(w))
    if (len(out)!=200 or out==base or set(out)!=set(base) or Counter(out)!=Counter(base)
        or budgets(out)!=budgets(base) or model_bytes(out)!=model_bytes(base)
        or tuple(w for w,c in rle(out))!=new_widths or tuple(c for w,c in rle(out))!=colors):
        return None,"wire_or_histogram_invariant"
    measured=_recall(target,out,pair)
    if any(abs(x-y)>1e-9 for x,y in zip(measured,after)):return None,"score_mismatch"
    return GeometryAdaptation(event.effect_id,event.event_id,widths,new_widths,out,pair,palette,
        digest(base),digest(out),rank[0],old,measured,before,((i,d),(j,q)),event.end,event.section.key,
        "experimental_boundary_nudge",scope(out,pair)),"geometry_aligned"

@lru_cache(maxsize=128)
def _cached(event,base):
    return _candidate(event,base)

def geometry_fit(event,base,*,predecessor_ack=()):
    if not isinstance(event,Candidate):return None,"invalid_candidate"
    if event.predecessor and (not isinstance(predecessor_ack,(tuple,list,set,frozenset)) or event.predecessor not in predecessor_ack):
        return None,"predecessor_unproven"
    if not 2<=len(event.geometry)<=6 or any(type(w) is not int or w<4 for w in event.geometry) or sum(event.geometry)!=200:
        return None,"invalid_cue_geometry"
    if not isinstance(base,(tuple,list)) or len(base)!=200 or any(type(c) is not str for c in base):
        return None,"invalid_base"
    return _cached(event,tuple(base))

def choose_geometry(plan,position_s,base,*,enabled=(),predecessor_ack=()):
    if not isinstance(plan,EffectPlan) or type(position_s) not in (int,float) or not isfinite(position_s):
        return None,"invalid_plan_position"
    on=enabled_ids(enabled)
    if not on:return None,"disabled"
    due=plan.candidates_at(position_s,on)
    if not due:return None,"no_current_cue"
    due=sorted(due,key=lambda x:(PRIORITY.index(x.effect_id),x.start,x.event_id))[:MAX_CUES]
    fits=[x for c in due if (x:=geometry_fit(c,base,predecessor_ack=predecessor_ack)[0]) is not None]
    if not fits:return None,"no_eligible_geometry"
    best=max(x.overlap for x in fits)
    return max((x for x in fits if x.overlap>=best-.025),key=lambda x:(-PRIORITY.index(x.effect_id),x.overlap,
               min(x.recall),-sum(abs(d) for i,d in x.moves),x.proposed_sha)),"geometry_aligned"

def validate_geometry_packet(base,a):
    """Independent packet/metadata check; does not grant route or timing.

    Useful at a separate lease-origin/render boundary after a cached
    candidate was selected. Malformed or substituted metadata fails closed.
    """
    if type(a) is not GeometryAdaptation or a.optical_authority is not False or a.transport_authority is not False:
        return False
    if not isinstance(base,(list,tuple)) or len(base)!=200 or any(type(c) is not str for c in base):
        return False
    base=tuple(base);data=_prepare(base)
    if data is None:return False
    widths,colors,palette,ends,minima,groups=data
    p=a.pixels
    if (type(p) is not tuple or len(p)!=200 or any(type(c) is not str for c in p)
        or p==base or a.old_geometry!=widths or a.palette!=palette or a.original_sha!=digest(base)
        or a.proposed_sha!=digest(p) or a.label!="experimental_boundary_nudge"
        or type(a.moves) is not tuple or len(a.moves)!=2):return False
    if any(type(m) is not tuple or len(m)!=2 or type(m[0]) is not int or not 0<=m[0]<len(ends)
       or type(m[1]) is not int or not 0<abs(m[1])<=MAX_MOVE for m in a.moves):return False
    (i,d),(j,q)=a.moves
    if i>=j:return False
    group=next((g for pair,g in groups if pair==a.pair),None)
    if group is None:return False
    allowed={k:(c1,c2,lo,hi) for k,c1,c2,lo,hi in group}
    if i not in allowed or j not in allowed:return False
    ai,_,lo,hi=allowed[i];aj,_,jlo,jhi=allowed[j]
    if not lo<=d<=hi or not jlo<=q<=jhi or q!=(-d if ai==aj else d):return False
    moved=list(ends);moved[i]+=d;moved[j]+=q
    expected=tuple(v-u for u,v in zip((0,*moved),(*moved,200)))
    if expected!=a.new_geometry or any(w<m for w,m in zip(expected,minima)):return False
    parts=rle(p)
    return (tuple(w for w,c in parts)==expected and tuple(c for w,c in parts)==colors
        and Counter(p)==Counter(base) and budgets(p)==budgets(base) and model_bytes(p)==model_bytes(base)
        and a.optical_scope==scope(p,a.pair))

def validate_geometry_choice(plan,position_s,base,a,*,enabled=(),predecessor_ack=()):
    """Exact currently active musical candidate and independent score.

    Caller still must bind plan to source UID/epoch/settings and approved
    existing lease origin, and check current actual clock. No permission.
    """
    if not isinstance(plan,EffectPlan) or type(position_s) not in (int,float) or not isfinite(position_s):
        return False
    if not validate_geometry_packet(base,a):return False
    if any(type(x) not in (int,float) or not isfinite(x) for x in (a.baseline_overlap,a.overlap,a.cue_end)):return False
    due=plan.candidates_at(position_s,enabled_ids(enabled))
    due=sorted(due,key=lambda x:(PRIORITY.index(x.effect_id),x.start,x.event_id))[:MAX_CUES]
    e=next((x for x in due if x.event_id==a.event_id and x.effect_id==a.effect_id),None)
    if (e is None or e.section.key!=a.section_key or e.end!=a.cue_end or
        e.predecessor and (not isinstance(predecessor_ack,(tuple,list,set,frozenset)) or e.predecessor not in predecessor_ack)):
        return False
    target=_target(e,tuple(base),a.pair)
    if min(target.count(c) for c in a.pair)<18:return False
    before,after=_recall(target,base,a.pair),_recall(target,a.pixels,a.pair)
    old,new=sum(before)/2,sum(after)/2
    if min(after)<.60 or new<.70 or new<old+.05:return False
    if (a.baseline_recall!=before or a.recall!=after or
        abs(a.baseline_overlap-old)>1e-9 or abs(a.overlap-new)>1e-9):return False
    return True
