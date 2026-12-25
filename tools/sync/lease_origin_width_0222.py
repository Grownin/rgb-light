"""Existing optional spatial lease origin width-only adapter.

No lease/timer/route authority: prepare C source once on producer, bounded
current-frame prediction on sender. Existing old natural tail may cross a
source edge, user-approved only when all old commands are unchanged.
"""
from dataclasses import dataclass
from collections import Counter
from pathlib import Path
from hashlib import sha256
import json
from bisect import bisect_right
from math import floor,ceil,isfinite
from same_wire_geometry_0222 import choose_geometry,GeometryAdaptation,validate_geometry_choice
from same_wire_effects_0220 import budgets,rle
from inplace_draft_0217 import digest,model_bytes
from same_wire_gate_0220 import valid_identity
from spatial_dwell_025 import Lease,shape,ordinary
from send_policy import protected,mandatory
from original_composition import _instrument_protected
from c_source_reservation_0222 import prepare,advance_range,Interval,SourceReservation
MIN=.35
RESERVE=.015
def num(v):return type(v) in (int,float) and isfinite(v)
@dataclass(frozen=True,slots=True)
class Prepared:
    key:tuple
    plan:SourceReservation
    source_sha:str
    certificates:tuple
@dataclass(frozen=True,slots=True)
class WidthPrediction:
    adaptation:GeometryAdaptation
    predicted_overlap_s:float
    predicted_ack_s:float
    protected_ack_s:float
    old_family:str
    source_sha:str
    source_cursor_horizon:tuple
    predicted_lease_cap_s:float
    binding:object
    original_features:tuple
    model_certified_hold_s:float

def prepared(pilot,cfg,*,uid,settings_sha,direct):
    # Data certificates from verified old virtual seed opportunities only.
    # Never scan unrelated tracks or manufacture live retention evidence.
    from profile_paths import DATA_HOME
    path=DATA_HOME/"lease_width_certificates_0222.json"
    if not path.is_file() or path.is_symlink() or path.stat().st_size>65536:return None
    rows=json.loads(path.read_text())
    if not isinstance(rows,list) or len(rows)>128:return None
    eligible=[c for c in rows if isinstance(c,dict) and c.get("schema")==1 and c.get("uid")==uid
              and isinstance(c.get("settings"),dict) and all(cfg.get(k)==v for k,v in c["settings"].items())]
    if not eligible:return None
    if not direct:return None
    from pilot_forms import ROOT
    files=(ROOT/(uid+".rgbz"),ROOT.parent/"neural"/"maps"/(uid+".json.z"),ROOT.parent/"neural"/"stems"/uid/"light.z")
    if any(x.stat().st_size>16*1024**2 for x in files):return None
    actual={k:sha256(x.read_bytes()).hexdigest() for k,x in zip(("b","c","stem"),files)}
    content=digest(pilot.neural.m)
    eligible=[c for c in eligible if c.get("maps")==actual and c.get("c_content_sha")==content and
              num(c.get("model_hold_s")) and c["model_hold_s"]>=MIN and num(c.get("old_cap_s")) and c["old_cap_s"]>=MIN]
    if not eligible:return None
    p=prepare(pilot,cfg,direct=direct)
    if p is None or p.model.uid!=uid:return None
    return Prepared((uid,settings_sha,direct),p,p.source_sha,tuple(eligible))

def valid_origin(f):
    return (ordinary(f) and not protected(f) and not mandatory(f) and not _instrument_protected(f)
        and not any(f.get(k) for k in ("ai_downbeat","layer_entry","instrument_entrances","weak_mix_texture",
                                      "weak_percussion","percussion","reserve_bass","native_gradient")))

def source_clear(source,binding,f,transport,sparse,hard_ack):
    if (type(source) is not Prepared or source.key[:2]!=(binding.uid,binding.settings_sha)
            or not all(num(v) and v>=0 for v in (transport,sparse,hard_ack,f.get("advance")))):
        return None
    p=source.plan;m=p.model
    raw=binding.position_s
    # Exact current advance must match the actual producer. Bounded
    # source horizon through conservative predicted ACK plus .35s;
    # the already-existing natural tail is not claimed clear.
    cs=round(raw*100)
    a=advance_range(m,cs,Interval(transport,transport),Interval(sparse,sparse))
    if a is None or a[0]!=a[1] or 10*a[0]!=f["advance"]:return None
    start=max(0,floor(raw*100)-1)
    end=ceil((raw+max(0,hard_ack-binding.generation_s)+MIN)*100)+1
    if end-start>120 or end>=m.duration_cs:return None
    lo=m.duration_cs;hi=0
    for t in range(start,end+1):
        a=advance_range(m,t,Interval(transport,transport),Interval(sparse,sparse))
        if a is None:return None
        lo=min(lo,t+a[0]);hi=max(hi,t+a[1])
    bar=p.barrier;i=bisect_right(bar.ends,lo)
    if i<len(bar.intervals) and bar.intervals[i][0]<=hi:return None
    return lo,hi

def predict_width(plan,binding,features,base,*,source,transport,sparse,lane_budget,fill_hint,now,used=()):
    if not valid_identity(binding) or plan is None or (plan.uid,plan.track)!=(binding.uid,binding.track):return None,"width_binding"
    if not valid_origin(features):return None,"width_protected_origin"
    if not all(num(v) for v in (now,lane_budget,fill_hint)) or not 0<=now-binding.generation_s<=.12 or not .020<=lane_budget<=.36 or not 0<fill_hint<=.08:return None,"width_unknown_timing"
    if not all(num(features.get(k)) for k in ("advance","ai_left","next_kick")):return None,"width_unknown_deadline"
    base=tuple(base);old=shape(base)
    if old is None:return None,"width_unproven_seed_shape"
    if type(source) is not Prepared or source.key[:2]!=(binding.uid,binding.settings_sha):return None,"width_no_model_certificate"
    certs=tuple(c for c in source.certificates if abs(c["position_s"]-binding.position_s)<=.0005
                and c["advance_ms"]==features["advance"] and c["old_sha"]==digest(base))
    if not certs:return None,"width_no_certified_seed"
    hard=now+RESERVE+max(.230,lane_budget+.040);aesthetic=now+RESERVE+max(.230,lane_budget+.020)
    projected=Lease.seed(base,features,(binding.epoch,binding.brightness),binding.generation_s,hard,fill_hint)
    if projected is None or projected.until-hard<MIN:return None,"width_seed_forecast_short"
    horizon=source_clear(source,binding,features,transport,sparse,hard)
    if horizon is None:return None,"width_source_veto"
    g,reason=choose_geometry(plan,binding.position_s,base,enabled=tuple(range(1,26)))
    if g is None:return None,"width_"+reason
    cert=next((c for c in certs if c["event"]==g.event_id and c["new_sha"]==g.proposed_sha and tuple(c["section"])==g.section_key),None)
    if cert is None or not validate_geometry_choice(plan,binding.position_s,base,g,enabled=tuple(range(1,26))):return None,"width_certificate_mismatch"
    if g.event_id in used:return None,"already_attempted_cue"
    px=g.pixels;new=shape(px)
    if (type(g) is not GeometryAdaptation or g.optical_authority or g.transport_authority or not new or old.runs!=new.runs
            or g.original_sha!=digest(base) or g.proposed_sha!=digest(px) or px==base or Counter(px)!=Counter(base)
            or budgets(px)!=budgets(base) or model_bytes(px)!=model_bytes(base)
            or tuple(c for _,c in rle(px))!=tuple(c for _,c in rle(base))):
        return None,"width_wire_invariant"
    sec=g.section_key
    if sec[-1]!=features.get("ai_section") or not sec[1]<=binding.position_s<sec[2]:return None,"width_section_mismatch"
    hard_pos=binding.position_s+max(features["advance"]/1000,hard-binding.generation_s,0)
    ack_pos=binding.position_s+max(features["advance"]/1000,aesthetic-binding.generation_s,0)
    slack=min(sec[2]-hard_pos,binding.generation_s+min(features["next_kick"]/100,features["ai_left"])-hard)
    potential=min(.5,g.cue_end-ack_pos,slack,projected.until-hard)
    if potential<MIN:return None,"width_predicted_overlap_short"
    return WidthPrediction(g,potential,aesthetic,hard,"lease_origin_width",source.source_sha,horizon,projected.until-hard,
        binding,tuple(features[k] for k in ("advance","ai_left","next_kick","ai_section")),cert["model_hold_s"]),"width_predicted_advisory"

def recheck_width(p,binding,f,*,lane_budget,now):
    if type(p) is not WidthPrediction or not valid_identity(binding) or not valid_origin(f) or not all(num(x) for x in (lane_budget,now)) or not 0<=now-binding.generation_s<=.12:return False
    if not .020<=lane_budget<=.36 or p.binding!=binding or tuple(f.get(k) for k in ("advance","ai_left","next_kick","ai_section"))!=p.original_features:return False
    # Never wait for a computation or extend old timer. If reserve was
    # consumed, restore original approved bytes before dispatch.
    hard=now+max(.230,lane_budget+.040)
    if hard>p.protected_ack_s+1e-6:return False
    return min(p.adaptation.section_key[2]-binding.position_s-max(0,f["advance"]/1000,hard-binding.generation_s),
               binding.generation_s+min(f["next_kick"]/100,f["ai_left"])-hard)>=MIN
