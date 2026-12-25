"""Compare two already-admitted optional variants on one existing packet.
No new cues, payload, timing, routes or eligibility. Legacy bass wins ties.
"""
from math import isfinite
from itertools import groupby
from arrangement_013 import ArrangementPatch,Cue
from envelope_wave_012 import BassPatch,BassPulse
from send_policy import protected

def finite(x):return type(x) in (int,float) and isfinite(x)
ROLES=frozenset(("vocals","bass","drums","guitar","piano","other"))
def geometry(base,pixels):
    """Same ordered run colours/count, 200 LEDs; per-pixel energy unchanged."""
    if type(base) not in (list,tuple) or type(pixels) not in (list,tuple) or len(base)!=200 or len(pixels)!=200:return None
    def rgb(v):
        if type(v) is not str or len(v)!=7 or v[0]!="#":raise ValueError("rgb")
        return bytes.fromhex(v[1:])
    try:
        a=tuple(rgb(v) for v in base);b=tuple(rgb(v) for v in pixels)
    except (ValueError,TypeError):return None
    seq=lambda values:tuple(k for k,g in groupby(values))
    if not 2<=len(seq(a))<=14 or seq(a)!=seq(b):return None
    # Existing approved colours only; preserve black mask, RGB sum and peak per LED.
    if any((sum(x),max(x),not any(x))!=(sum(y),max(y),not any(y)) for x,y in zip(a,b)):return None
    changes=sum(x!=y for x,y in zip(a,b))
    return changes if 4<=changes<=15 else None

def compare(base,features,pulse,wave,arrangement,*,position,age):
    """Return (winner, reason) for an exact eligible conflict. Fails to old wave.
    Strong transition evidence comes from existing approved 6s plan detectors,
    not an estimated probability or new instrument classification.
    """
    if type(wave) is not BassPatch or type(arrangement) is not ArrangementPatch:return "wave","not_two_existing_candidates"
    if type(pulse) is not BassPulse or type(arrangement.cue) is not Cue:return "wave","missing_exact_evidence"
    if not finite(position) or not finite(age) or not 0<=age<=.18 or protected(features):return "wave","protected_or_expired"
    cue=arrangement.cue
    if not all(finite(v) for v in (cue.start,cue.end,cue.evidence,pulse.start,pulse.end,pulse.chain_proof)) or not (
            pulse.start<=position<pulse.end and cue.start<=position<cue.end and cue.evidence<=position):
        return "wave","edge_not_confirmed_at_position"
    if min(cue.end-position,pulse.end-position)-age<.35:return "wave","short_optional_window"
    wa=geometry(base,wave.pixels);ar=geometry(base,arrangement.pixels)
    if wa is None or ar is None:return "wave","geometry_or_energy_not_interchangeable"
    # Viewer-tested pair is an additional confidence factor, not universal
    # proof. Already approved unmeasured colours can remain candidates, but
    # do not override a known observed pair with weaker geometric contrast.
    if wave.palette=="observed-cool-pair" and arrangement.observed_pair is not True:
        return "wave","weaker_historical_contrast"
    # Existing arrangement detector already requires >=5 moved LEDs. Do
    # not infer physical visibility by comparing width to the bass wave;
    # stronger structural evidence may warrant that existing smaller patch.
    if ar<5:return "wave","smaller_visible_geometry"
    if cue.kind in ("layer-gap","layer-return"):
        roles={r for r in cue.changes if r in ROLES}
        remains={r for r in cue.remains if r in ROLES}
        if len(roles)>=2 and remains and not roles&remains and position-cue.evidence<=1.0:
            return "arrangement","verified_multi_layer_transition"
        return "wave","weak_or_late_transition"
    if cue.kind=="texture":
        roles={};invalid=False
        for value in cue.changes:
            if type(value) is not str or ":" not in value:invalid=True;break
            role,direction=value.split(":",1)
            if role not in ROLES or direction not in ("up","down") or role in roles:invalid=True;break
            roles[role]=direction
        # Existing texture detector requires sustained relative changes,
        # at least one >=15dB, and opposite sign in separate source groups.
        if not invalid and len(roles)>=2 and set(roles.values())=={"up","down"} and position-cue.evidence<=2.0 and not cue.quiet_context:
            return "arrangement","verified_sustained_relative_exchange"
        return "wave","texture_not_stronger"
    return "wave","legacy_bass_priority"
