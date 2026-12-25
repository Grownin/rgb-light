"""Pure, local colour substitution on an already-approved optional C upload."""
from dataclasses import dataclass
from itertools import groupby
from math import isfinite
import re

from instrument_cues_v2 import CueEvent, CuePlan
from send_policy import protected as send_protected

LEDS = 200
MAX_CHANGED = 26
BLUE, TURQUOISE = "#010102", "#010201"  # User-observed bulk pair, not an optical equality measurement.
PAIR = (BLUE,TURQUOISE)
_RGB = re.compile(r"#[0-9a-f]{6}")
_SECTIONS = frozenset(("verse","chorus","intro","bridge","outro","inst","solo"))
_AREA = {"voice":1,"bass":0,"other":2,"guitar":1,"stereo-left":0,"stereo-right":2}


def _number(x, low, high):
    return type(x) in (int,float) and low<=x<=high and isfinite(x)


def _bounds(room):
    if (type(room) in (tuple,list) and len(room)==3 and all(type(x) is int for x in room)
            and 0<room[0]<room[1]<room[2]==LEDS):
        return (0,*room)
    return None


def _corroborates(f, event):
    if event.source=="primary-6s-guitar":
        return event.role=="guitar" and event.kind in ("guitar-entry","guitar-repeat")
    if event.source=="primary-6s-stereo":
        return event.role==event.kind and event.kind in ("stereo-left","stereo-right")
    layers = f.get("instrument_layers")
    layer = layers.get(event.role) if type(layers) is dict else None
    if (type(layer) is not dict or layer.get("active") is not True
            or not _number(layer.get("body"),.18,1)):
        return False
    if event.source in ("local-pyin","primary-6s-pyin"):
        return (event.kind in ("pitch-up","pitch-down") and event.role=="voice"
                and _number(f.get("stem_voice"),.18,1))
    if event.source!="cached-stem-envelope" or event.kind not in ("entry","lift"):
        return False
    active=f.get("instrument_entrances")
    return type(active) in (list,tuple) and any(
        type(c) is dict and c.get("role")==event.role and c.get("kind")==event.kind and
        c.get("time_ms")==event.evidence_ms for c in active)


@dataclass(frozen=True, slots=True)
class AccentPatch:
    pixels: tuple[str, ...]
    key: tuple
    start: int
    end: int
    before: str
    after: str
    cue: CueEvent

    @property
    def details(self):
        return self.cue.public()|dict(led_from=self.start,led_to_exclusive=self.end,
                                      led_count=self.end-self.start,from_rgb=self.before,to_rgb=self.after)


def accent_bulk(payload, features, plan, *, position, age, room,
                spatial_approved=False, protected=False, blocked=False):
    """Only replace one complete run, never split/merge, add a packet or alter a timing decision.

    Caller owns exact C UID preparation, queue/epoch checks, foreground priority,
    final deadline and one successful ACK per key. No side effects or I/O here.
    """
    if (spatial_approved is not True or protected is not False or blocked is not False
            or type(plan) is not CuePlan or type(features) is not dict
            or not _number(age,0,.16) or not _number(position,0,3*3600)
            or features.get("mapped") is not True or features.get("direct_fill") is not True
            or type(features.get("ai_section")) is not str or features["ai_section"] not in _SECTIONS
            or send_protected(features)
            or any(features.get(k) for k in ("weak_mix_texture","weak_percussion_ack","percussion","ai_downbeat"))
            or not _number(features.get("ai_age"),.75,3*3600)
            or not _number(features.get("ai_left"),.75+age,3*3600)
            or not _number(features.get("kick_age"),35,3*3600*100)
            or not _number(features.get("next_kick"),42+100*age,3*3600*100)):
        return None
    # The original sender's earlier release/deadline gates remain in force.
    # Use the first 350–380 ms recovery edge only when the mapped next kick
    # is more than two seconds away. Don't open an interval in a dense groove.
    if features["kick_age"]<38 and features["next_kick"]<200+100*age:
        return None
    ctx=features.get("_diagnostic")
    if (type(ctx) is not dict or ctx.get("track")!=plan.track or
            not _number(ctx.get("position_s"),0,3*3600) or abs(ctx["position_s"]-position)>.001):
        return None
    event=plan.at(position)
    bounds=_bounds(room)
    if (event is None or bounds is None or event.role not in _AREA
            or (position+age+.10)*1000>=event.end_ms or not _corroborates(features,event)):
        return None
    if (type(payload) not in (list,tuple) or len(payload)!=LEDS
            or any(type(c) is not str or _RGB.fullmatch(c) is None for c in payload)):
        return None
    rs=[]; j=0
    for c,g in groupby(payload):
        end=j+sum(1 for _ in g)
        rs.append((j,end,c));j=end
    if len(rs)<2:
        return None
    # Choose hues that are independently visible on the owner's bulk route;
    # never broaden the palette or synthesize a substitute at another budget.
    # A new sustained bass entrance can contrast on the desk; a lift
    # inside an already playing bass layer keeps its restrained blue target.
    # The wording is a palette convention, not a measured optical intensity.
    to_blue=(event.kind in ("pitch-down","guitar-repeat","stereo-right")
             or (event.role=="bass" and event.kind=="lift"))
    target=BLUE if to_blue else TURQUOISE
    area=_AREA[event.role]
    lo,hi=bounds[area:area+2]
    def complete_runs(target):
        original=TURQUOISE if target==BLUE else BLUE
        choices=[]
        for i,(a,b,c) in enumerate(rs):
            if (c!=original or not lo<=a<b<=hi or not 6<=b-a<=MAX_CHANGED
                    or (i and rs[i-1][2]==target) or (i+1<len(rs) and rs[i+1][2]==target)):
                continue
            # Only one already-existing unsplittable run; never add packets.
            choices.append((b-a,abs(lo+hi-a-b),a,b))
        return original,choices
    original,choices=complete_runs(target)
    if not choices and event.source in ("primary-6s-guitar","primary-6s-stereo"):
        # Position carries the stereo/part meaning, not the preferred hue.
        # The reverse of this same calibrated pair is also allowed, without
        # a geometry, intensity or run-boundary change.
        target=original
        original,choices=complete_runs(target)
    if not choices:return None
    _,_,a,b=min(choices)
    changed=tuple(payload[:a])+(target,)*(b-a)+tuple(payload[b:])
    return AccentPatch(changed,(plan.uid,*event.identity),a,b,original,target,event)
