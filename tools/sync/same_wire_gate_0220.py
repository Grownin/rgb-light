"""Final gate for an ALREADY approved optional wire payload.
Pure; no sender, no extra scheduling, no C free-window requirement.
The caller must be the final original sender and prove current approval.
"""
from dataclasses import dataclass
from math import isfinite
from passive_timing_0214 import identity
from send_policy import protected
from original_composition import _instrument_protected
from same_wire_effects_0220 import Adaptation,rle,budgets,choose
from inplace_draft_0217 import digest,model_bytes

OLD_FAMILIES=frozenset(("arrangement","bass_wave","additional","primary","instrument"))
def number(x):return type(x) in (int,float) and isfinite(x)

@dataclass(frozen=True,slots=True)
class FrameIdentity:
    track:str
    uid:str
    epoch:int
    settings_sha:str
    brightness:int
    frame_id:int
    position_s:float
    generation_s:float

@dataclass(frozen=True,slots=True)
class Approval:
    binding:FrameIdentity
    family:str
    original_payload_sha:str
    route:str
    already_approved:bool
    original_optional:bool
    original_hold_lower_s:float
    original_next_dispatch_s:float
    original_send_s:float
    original_ack_s:float
    current_frame_confirmed:bool
    # Caller must guarantee no route/queue/hold action or feedback change.
    same_dispatch_contract:bool
    no_active_spatial_lease:bool

@dataclass(frozen=True,slots=True)
class Decision:
    pixels:tuple
    effect_id:int
    event_id:str
    old_family:str
    old_payload_sha:str
    new_payload_sha:str
    natural_hold_lower_s:float
    cue_overlap_s:float
    cue_tail_s:float
    adaptation:Adaptation
    # This is an optical-advisory experiment, NOT calibrated perception.
    optical_authority:bool=False
    extra_sends:int=0

def valid_identity(x):
    return (type(x) is FrameIdentity and type(x.track) is str and x.track.startswith("C · AI · ")
        and type(x.uid) is str and len(x.uid)>64 and identity(x.settings_sha)
        and type(x.epoch) is int and x.epoch>=0 and type(x.frame_id) is int and x.frame_id>0
        and type(x.brightness) is int and x.brightness in (2,3)
        and number(x.position_s) and x.position_s>=0 and number(x.generation_s))

def gate(plan,generated,current,features,base,approval,*,opt_in=False,enabled=(),predecessor_ack=(),previous=None):
    """Returns only a replacement pixel list for the *same* approved call,
    or None/reason. Original caller owns actual dispatch/ACK/lease state.
    No requirement for an additional C free window or new stage/recovery.
    """
    if opt_in is not True:return None,"disabled"
    if not valid_identity(generated) or generated!=current:return None,"stale_source_epoch_settings"
    if type(approval) is not Approval or approval.binding!=current:return None,"missing_original_approval"
    if (approval.family not in OLD_FAMILIES or approval.route!="bulk" or approval.already_approved is not True
        or approval.original_optional is not True or approval.current_frame_confirmed is not True
        or approval.same_dispatch_contract is not True or approval.no_active_spatial_lease is not True):
        return None,"not_approved_existing_optional"
    if not isinstance(features,dict) or protected(features) or _instrument_protected(features) or features.get("ai_downbeat") or features.get("weak_mix_texture") or features.get("weak_percussion") or features.get("percussion"):
        return None,"protected"
    if not all(number(x) for x in (approval.original_hold_lower_s,approval.original_next_dispatch_s,approval.original_send_s,approval.original_ack_s)):
        return None,"unknown_natural_hold"
    if (approval.original_hold_lower_s<.35 or not generated.generation_s<=approval.original_send_s<=approval.original_ack_s<=approval.original_next_dispatch_s
        or abs(approval.original_next_dispatch_s-approval.original_ack_s-approval.original_hold_lower_s)>1e-6):
        return None,"insufficient_or_unproven_hold"
    if plan is None or plan.track!=current.track or plan.uid!=current.uid:return None,"map_mismatch"
    base=tuple(base)
    if model_bytes(base) is None or budgets(base) is None or digest(base)!=approval.original_payload_sha:return None,"base_payload_mismatch"
    proposal,why=choose(plan,current.position_s,base,enabled=enabled,predecessor_ack=predecessor_ack,previous=previous)
    if proposal is None:return None,why
    # Independently repeat all safety checks at the last boundary. No
    # palette scope may assert user visibility outside observed layout.
    p=proposal.pixels
    if (type(proposal) is not Adaptation or proposal.optical_authority or proposal.transport_authority
        or proposal.original_sha!=approval.original_payload_sha or proposal.proposed_sha!=digest(p)
        or p==base or len(p)!=200 or set(p)!=set(base)
        or budgets(p)!=budgets(base) or model_bytes(p)!=model_bytes(base)
        or tuple(n for n,_ in rle(p))!=tuple(n for n,_ in rle(base))):
        return None,"wire_invariant"
    if not number(proposal.cue_end) or not current.position_s<proposal.cue_end:return None,"stale_cue"
    # Current raw position was captured at generation, and C also expresses
    # an advanced score cursor. Use the later conservative score estimate
    # at ACK, not raw cue remaining before transmission. No new free slot.
    if not all(number(features.get(k)) for k in ("advance","ai_left","next_kick")):
        return None,"unknown_protected_deadline"
    if features["ai_left"]<0 or features["next_kick"]<0:return None,"unknown_protected_deadline"
    section=proposal.section_key
    if (not isinstance(section,tuple) or len(section)!=4 or section[-1]!=features.get("ai_section")
        or not number(section[1]) or not number(section[2]) or not section[1]<=current.position_s<section[2]):
        return None,"section_mismatch"
    deadline=current.generation_s+min(features["ai_left"],features["next_kick"]/100)
    if approval.original_next_dispatch_s>deadline:return None,"crosses_protected_dispatch"
    ack_pos=current.position_s+max(0.,features["advance"]/1000,approval.original_ack_s-current.generation_s)
    cue_remaining=min(proposal.cue_end,section[2])-ack_pos
    overlap=min(approval.original_hold_lower_s,max(0.,cue_remaining))
    if overlap<.35:return None,"insufficient_cue_overlap"
    tail=max(0.,approval.original_hold_lower_s-overlap)
    # Existing tail is reported, not attributed to new cue. Do not extend,
    # shorten or create a return command. Original next dispatch unchanged.
    return Decision(p,proposal.effect_id,proposal.event_id,approval.family,proposal.original_sha,
       proposal.proposed_sha,approval.original_hold_lower_s,overlap,tail,proposal),"same_wire_advisory"
