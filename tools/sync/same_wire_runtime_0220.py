"""Opt-in narrow existing optional bulk color permutation.

Aesthetic potential is predicted, not future ACK proof. Never selects a route,
sends an extra packet, extends the source hold, or changes scheduler state.
"""
from dataclasses import dataclass
from collections import OrderedDict,Counter
from math import isfinite
from same_wire_effects_0220 import budgets,rle,Adaptation
from same_wire_dp_0222 import choose_bounded,MAX_PALETTE
from inplace_draft_0217 import digest,model_bytes
from send_policy import protected
from original_composition import _instrument_protected
from same_wire_gate_0220 import FrameIdentity,valid_identity,OLD_FAMILIES

def num(x):return type(x) in (int,float) and isfinite(x)
@dataclass(frozen=True,slots=True)
class Prediction:
    adaptation:Adaptation
    predicted_overlap_s:float
    predicted_ack_s:float
    protected_ack_s:float
    old_family:str

def predict(plan,binding,features,base,*,family,lane_budget,now,used=()):
    if not valid_identity(binding) or family not in OLD_FAMILIES:return None,"binding_or_family"
    if plan is None or plan.uid!=binding.uid or plan.track!=binding.track:return None,"map_mismatch"
    if (not isinstance(features,dict) or protected(features) or _instrument_protected(features)
            or features.get("ai_downbeat") or features.get("weak_mix_texture")
            or features.get("weak_percussion") or features.get("percussion")):
        return None,"protected"
    if not num(now) or not 0<=now-binding.generation_s<=.12 or not num(lane_budget) or not .020<=lane_budget<=.36:
        return None,"unknown_current_timing"
    if not all(num(features.get(x)) for x in ("advance","ai_left","next_kick")) or min(features["ai_left"],features["next_kick"])<0:return None,"unknown_protected_deadline"
    base=tuple(base)
    # Two-color branch is unchanged. Three/four-color assignment has a
    # fixed DP state/cue bound; never use unbounded permutation enumeration.
    if len(base)!=200 or not 2<=len(set(base))<=MAX_PALETTE or model_bytes(base) is None:return None,"outside_bounded_shape"
    multi=len(set(base))>2
    proposal,why=choose_bounded(plan,binding.position_s,base,enabled=tuple(range(1,26)))
    if proposal is None:return None,why
    if proposal.event_id in used:return None,"already_attempted_cue"
    p=proposal.pixels
    if (type(proposal) is not Adaptation or proposal.optical_authority or proposal.transport_authority
        or proposal.original_sha!=digest(base) or proposal.proposed_sha!=digest(p)
        or p==base or len(p)!=200 or set(p)!=set(base) or budgets(p)!=budgets(base)
        or model_bytes(p)!=model_bytes(base) or tuple(n for n,_ in rle(p))!=tuple(n for n,_ in rle(base))):
        return None,"wire_invariant"
    sec=proposal.section_key
    if sec[-1]!=features.get("ai_section") or not sec[1]<=binding.position_s<sec[2]:return None,"section_mismatch"
    # Existing measured packet class as upper-entry research estimate only.
    # No assurance next ordinary dispatch will actually leave this much hold.
    # Split only aesthetic cue onset estimate from the original hard C
    # safety margin. Hard section/kick budget still +40ms; no route/hold or
    # protected deadline is relaxed. +20ms is a forecast, not an ACK claim.
    # Multi-color search has extra conservative computation reserve;
    # pure prediction never treats it as a measured transmission cost.
    reserve=.015 if multi else 0.
    hard_ack=now+reserve+max(.230,lane_budget+.040)
    aesthetic_ack=now+reserve+max(.230,lane_budget+.020)
    hard_pos=binding.position_s+max(0.,features["advance"]/1000,hard_ack-binding.generation_s)
    aesthetic_pos=binding.position_s+max(0.,features["advance"]/1000,aesthetic_ack-binding.generation_s)
    protected_end=binding.generation_s+min(features["next_kick"]/100,features["ai_left"])
    hard_slack=min(sec[2]-hard_pos,protected_end-hard_ack)
    if hard_slack<.35:return None,"protected_budget_short"
    potential=min(.5,proposal.cue_end-aesthetic_pos,hard_slack)
    if potential<.35:return None,"predicted_overlap_short"
    return Prediction(proposal,potential,aesthetic_ack,hard_ack,family),"same_wire_predicted_advisory"

def recheck_multicolor(prediction,binding,features,*,lane_budget,now):
    """Called at the final pre-dispatch boundary with the actual clock.

    The original baseline packet must still be sent as originally selected
    if the adaptation took longer than its conservative reserve. This is
    not an extra send, lease grant or optical authority.
    """
    if type(prediction) is not Prediction:return False
    if len(prediction.adaptation.palette)<=2:return True
    if not valid_identity(binding) or not num(now) or not num(lane_budget) or not .020<=lane_budget<=.36:return False
    if not 0<=now-binding.generation_s<=.12:return False
    if (not isinstance(features,dict) or protected(features) or _instrument_protected(features)
        or features.get("ai_downbeat") or features.get("weak_mix_texture") or features.get("weak_percussion")
        or features.get("percussion")):return False
    if not all(num(features.get(x)) for x in ("advance","ai_left","next_kick")) or min(features["ai_left"],features["next_kick"])<0:return False
    hard_ack=now+max(.230,lane_budget+.040)
    aesthetic_ack=now+max(.230,lane_budget+.020)
    # The old forecast already reserved 15ms for computation. If real
    # elapsed time consumed more of that reserve, preserve original bytes.
    if hard_ack>prediction.protected_ack_s+1e-6:return False
    p=prediction.adaptation;sec=p.section_key
    if sec[-1]!=features.get("ai_section") or not sec[1]<=binding.position_s<sec[2]:return False
    hard_pos=binding.position_s+max(0.,features["advance"]/1000,hard_ack-binding.generation_s)
    aesthetic_pos=binding.position_s+max(0.,features["advance"]/1000,aesthetic_ack-binding.generation_s)
    protected_end=binding.generation_s+min(features["next_kick"]/100,features["ai_left"])
    return min(sec[2]-hard_pos,protected_end-hard_ack,p.cue_end-aesthetic_pos)>=.35

class Runtime:
    """Session-scoped plan loader + one-shot cue ledger. No dispatch state."""
    def __init__(self,meter,loader=None):
        if loader is None:
            from effect_candidates_0216 import EffectCandidateView
            loader=EffectCandidateView().loader()
        self.loader=loader;self.meter=meter
        self.used=OrderedDict();self.pending=None;self.pending_width=None;self.epoch=None
        self.plan_key=None;self.map_status="waiting";self.reasons=Counter();self.observed_event_epoch=None
        self.last_snapshot_at=None
        self.width_source_key=None;self.width_source=None
    def note(self,reason,*,now=None):
        # Fixed-size summary, not one journal event per skipped packet.
        if not isinstance(reason,str) or not reason or len(reason)>90:reason="unknown"
        if reason not in self.reasons and len(self.reasons)>=48:reason="other"
        self.reasons[reason]+=1
    def _summary(self,now=None,final=False):
        # Called after original API completion/failure (or stop), never before
        # the original dispatch. Avoid lock/log work on the decision path.
        if final or (num(now) and (self.last_snapshot_at is None or now-self.last_snapshot_at>=20.)):
            self.last_snapshot_at=now
            self.meter.event("same_wire_creative_summary",{},reasons=dict(self.reasons),plan_status=self.map_status,
                final=final,scope="diagnostic_only")
    def observe_map(self,track,uid,*,mapped=True,event_epoch=None):
        # Temporary mapping loss does not invalidate immutable validated
        # sidecar. Exact source replacement still clears the loader; sender
        # requires current mapped frame/UID/settings/map epoch to propose.
        if mapped is not True or not isinstance(track,str) or not isinstance(uid,str):
            return (self.map_status if self.plan_key else "waiting",None)
        key=(track,uid)
        if self.plan_key is not None and self.plan_key!=key:self.invalidate()
        self.plan_key=key
        if isinstance(event_epoch,(tuple,list)) and len(event_epoch)==2 and isinstance(event_epoch[0],(tuple,list)) and tuple(event_epoch[0])==key and type(event_epoch[1]) is int:
            self.observed_event_epoch=(tuple(event_epoch[0]),event_epoch[1])
        status,plan=self.loader.observe(track,uid)
        self.map_status=status
        return status,plan
    def observe_width_source(self,pilot,cfg,uid,settings_sha,*,direct):
        # Producer only; no map/metadata scan in the final dispatch path.
        key=(uid,settings_sha,direct,id(getattr(pilot,"data",None)),id(getattr(pilot,"neural",None)))
        if self.width_source_key==key:return
        self.width_source_key=key;self.width_source=None
        try:
            from lease_origin_width_0222 import prepared
            self.width_source=prepared(pilot,cfg,uid=uid,settings_sha=settings_sha,direct=direct)
        except (OSError,RuntimeError,TypeError,ValueError,AttributeError,KeyError,ImportError):
            self.width_source=None
    def invalidate(self):
        self.loader.invalidate()
        self.width_source_key=None;self.width_source=None
        self.plan_key=None;self.map_status="waiting";self.observed_event_epoch=None
    def close(self):
        self.loader.close()
        self._summary(final=True)
    def propose(self,binding,features,base,*,family,lane_budget,now,event_epoch=None,width_args=None):
        # Sender frame freshness uses map_epoch, while one-shot cue dedup
        # uses the confirmed source/seek ledger generation when available.
        # A transient mapper dropout must not re-arm an attempted cue.
        if (isinstance(event_epoch,(tuple,list)) and len(event_epoch)==2
            and isinstance(event_epoch[0],(tuple,list)) and tuple(event_epoch[0])==(binding.track,binding.uid) and type(event_epoch[1]) is int):
            ledger_epoch=(tuple(event_epoch[0]),event_epoch[1])
        else:ledger_epoch=binding.epoch
        ep=(binding.track,binding.uid,ledger_epoch,binding.settings_sha,binding.brightness)
        if ep!=self.epoch:
            self.epoch=ep;self.used.clear()
        status,plan=self.loader.current(binding.track,binding.uid)
        self.map_status=status
        if status!="ready" or plan is None:
            reason="plan_"+(status if status in ("waiting","loading","missing","stale","invalid","no-supported-cues","pending-alignment","verified-silent-c-only") else "unavailable")
            self.note(reason,now=now);return None,reason
        if family=="lease_origin_width" and isinstance(width_args,dict):
            from lease_origin_width_0222 import predict_width
            result,reason=predict_width(plan,binding,features,base,source=self.width_source,
                lane_budget=lane_budget,now=now,used=self.used,**width_args)
        else:
            result,reason=predict(plan,binding,features,base,family=family,lane_budget=lane_budget,now=now,used=self.used)
        self.note(reason,now=now)
        return result,reason
    def record_applied(self,ctx,prediction,ack_s,confirmed):
        if confirmed is not True:return
        a=prediction.adaptation
        if len(self.used)>=256:self.used.popitem(last=False)
        self.used[a.event_id]=True
        self.pending=(dict(ctx),a.event_id,ack_s,prediction.predicted_overlap_s)
        width=prediction.old_family=="lease_origin_width"
        self.pending_width=None
        if width:
            b=prediction.binding
            ack_pos=b.position_s+max(0.,ack_s-b.generation_s,prediction.original_features[0]/1000)
            self.pending_width=dict(binding=b,cue_remaining_s=max(0.,min(a.cue_end,a.section_key[2])-ack_pos),
                seed_confirmed=False,actual_cap_s=None)
        details=(dict(changed_leds=sum(abs(d) for _,d in a.moves),geometry=a.new_geometry,
            original_geometry=a.old_geometry,source_sha=prediction.source_sha,
            source_cursor_horizon=prediction.source_cursor_horizon,
            predicted_lease_cap_s=prediction.predicted_lease_cap_s,
            model_certified_hold_s=prediction.model_certified_hold_s,model_hold_scope="virtual old seed only",
            existing_tail_only=True) if width else dict(changed_leds=a.changed_leds,geometry=a.geometry))
        self.meter.event("same_wire_creative_ack",ctx,old_family=prediction.old_family,event_id=a.event_id,effect_id=a.effect_id,
           original_sha=a.original_sha,actual_sha=a.proposed_sha,predicted_overlap_s=prediction.predicted_overlap_s,
           aesthetic_ack_estimate_s=prediction.predicted_ack_s,protected_ack_estimate_s=prediction.protected_ack_s,
           overlap=a.overlap,optical_scope=a.optical_scope,
           label=a.label,physical_visibility_confirmed=False,extra_sends=0,**details)
    def confirm_width_seed(self,ctx,lease,at):
        w=self.pending_width
        if w is None:return
        b=w["binding"]
        if ctx.get("frame_id")!=b.frame_id or ctx.get("map_uid")!=b.uid or ctx.get("map_epoch")!=b.epoch:return
        if lease is not None and num(at) and num(lease.until) and lease.until>=at:
            w["seed_confirmed"]=True;w["actual_cap_s"]=lease.until-at
    def observe_next_send(self,sent):
        p=self.pending
        self._summary(now=sent)
        if p is None or not num(sent) or sent<p[2]:return
        self.pending=None
        w=self.pending_width;self.pending_width=None
        ctx,event_id,ack,predicted=p
        hold=sent-ack
        stale=ctx.get("cue_ledger_epoch")!=self.observed_event_epoch
        overlap=(min(hold,w["cue_remaining_s"],w["actual_cap_s"]) if w and w["seed_confirmed"] and not stale else None)
        details=(dict(actual_width_seed=w["seed_confirmed"],actual_old_lease_cap_s=w["actual_cap_s"],
             actual_cue_remaining_s=w["cue_remaining_s"],qualified_width_overlap_s=overlap,
             preexisting_tail_s=max(0.,hold-overlap) if overlap is not None else None) if w else {})
        self.meter.event("same_wire_creative_hold",ctx,event_id=event_id,ack_to_next_send_s=hold,
            predicted_overlap_s=predicted,short=(overlap is None or overlap<.35) if w else hold<.35,retry_same_event=False,
            source_or_seek_changed=stale,physical_visibility_confirmed=False,**details)
