"""Optional C-palette decoration of an *already approved* 200-LED software frame.

Never schedules commands. The caller must retain the original raw frame for
deduplication, route selection, clock prediction, and the kick/recovery path.
The channel sum and peak here are digital invariants, not measured luminance.
"""
import math
import colorsys
from bisect import bisect_right
from itertools import permutations
from functools import lru_cache
from itertools import groupby
from instrument_plan import LayerEntries, ROLES

LEDS = 200
# Both ends were distinguishable in the user's strip test; in particular,
# sum=4 AND peak=2 at both ends. The other calibration pairs which change
# peak/value are deliberately not used as equivalents.
_CALIBRATED = {(1, 2, 1): (1, 1, 2), (1, 1, 2): (1, 2, 1)}
# Actual calibration endpoints, never extrapolated to untested code budgets.
# The RGB 3-unit pair was less confidently distinguished than the 4-unit one.
_VISUAL_PAIRS = {(4, 2): ("#010102", "#010201"), (3, 2): ("#000102", "#000201")}


@lru_cache(maxsize=512)
def calibrated_ink(value, prefer_green, make_visible=False):
    """Opt-in C accent at identical pixel sum/peak. No hue claim outside
    the calibrated pairs and no forced colour on black or neutral pixels."""
    rgb = bytes.fromhex(value[1:])
    if not any(rgb) or max(rgb) == min(rgb):
        return value
    pair = _VISUAL_PAIRS.get((sum(rgb), max(rgb)))
    if pair is None:
        return value
    output = pair[int(bool(prefer_green))]
    if make_visible and output == value:
        return pair[1 - int(bool(prefer_green))]
    return output
_HEX = frozenset("0123456789abcdefABCDEF")
# Test for presence where zero/phase 0 is a meaningful scene instruction.
_EXCLUSIVE = ("native_gradient", "ai_gap", "ai_fade", "ai_relight", "ai_fifth",
              "ai_snare", "ai_drum", "ai_blackout", "ai_lattice", "ai_sparse",
              "ai_cool_tail", "ai_entry", "ai_fill", "ai_return", "ai_relax")
_ACTIVE = ("impact","drum","lit","reserve_bass","hold","whole","section_peak",
           "ai_strong","ai_cut","ai_bass","ai_swell","ai_crest","ai_build")
_QUIET = {"drop", "break", "breakdown", "silence", "start", "end"}


def _time(value):
    return type(value) in (int,float) and math.isfinite(value) and value >= 0


def _eligible(f, uniform):
    if (not isinstance(f,dict) or f.get("mapped") is not True
            or f.get("direct_fill") is not True
            or not isinstance(f.get("ai_section"),str) or not f["ai_section"]
            or f["ai_section"] in _QUIET or f.get("structure") in _QUIET
            or any(k in f for k in _EXCLUSIVE) or any(f.get(k) for k in _ACTIVE)):
        return False
    age,until=f.get("kick_age"),f.get("next_kick")
    if not _time(age) or not _time(until):
        return False
    # centiseconds, from the ORIGINAL C schedule; leave the entire onset,
    # release, and a protected radio slot before the next planned drum.
    if age < 60 or until < (200 if uniform else 80):
        return False
    # Do not recolour across a known section boundary either. A missing
    # authentic C section age/remaining time means we cannot establish a gap.
    a,b=f.get("ai_age"),f.get("ai_left")
    return _time(a) and _time(b) and a>=.65 and b>=(2. if uniform else .8)


@lru_cache(maxsize=256)
def _alt(value):
    rgb=tuple(bytes.fromhex(value[1:]))
    if rgb in _CALIBRATED:
        return "#"+bytes(_CALIBRATED[rgb]).hex()
    if max(rgb)==min(rgb) or sum(c!=0 for c in rgb)<2:
        return value  # black, achromatic or single-primary: no forced hue jump
    if rgb in ((0,2,1),(0,1,2)):
        return "#000102" if rgb==(0,2,1) else "#000201"
    # Borrow exactly one channel unit. Keep peak and total; prefer the
    # strongest original colour family, then its existing active channels.
    candidates=[]
    for source in range(3):
        for target in range(3):
            if source==target or not rgb[source]:
                continue
            v=list(rgb);v[source]-=1;v[target]+=1
            if max(v)!=max(rgb) or sum(c!=0 for c in v)<2:
                continue
            old_peaks={i for i,c in enumerate(rgb) if c==max(rgb)}
            k=(any(v[i]==max(rgb) for i in old_peaks),
               sum(bool(r)==bool(n) for r,n in zip(rgb,v)),
               v[2],v[1],v[0])
            candidates.append((k,v))
    return "#"+bytes(max(candidates)[1]).hex() if candidates else value


def propose_zones(pixels, features, *, allow_uniform=False):
    """Return a new 200-colour tuple or None (use the untouched original).

    A confirmed long-gap uniform *software* fill can optionally become TWO
    broad contiguous halves; caller must separately check real bulk budget.
    In a pre-existing bulk drawing entire lit runs can be recoloured but no
    run may be split or merged. No new commands, note triggers or oscillators.
    """
    if type(pixels) not in (tuple,list) or len(pixels)!=LEDS:
        return None
    if not _eligible(features,False):
        return None
    if any(not isinstance(s,str) or len(s)!=7 or s[0]!="#" or
           any(ch not in _HEX for ch in s[1:]) for s in pixels):
        return None
    p=tuple(s.lower() for s in pixels)
    if any(sum(bytes.fromhex(s[1:]))>7 for s in set(p)): # original LIMIT 3
        return None
    runs=[(s,sum(1 for _ in g)) for s,g in groupby(p)]
    if len(runs)==1:
        if allow_uniform is not True or not _eligible(features,True):
            return None
        s=p[0];role=features.get("layer_entry")
        alt=role_color(s,role) if role in ROLE_HUE else _alt(s)
        if alt==s:
            alt=_alt(s)
        width=ROLE_WIDTH.get(role,LEDS//2)
        return (s,)*(LEDS-width)+(alt,)*width if alt!=s else None
    # Fixed zones in wire order only, not claimed as a calibrated room map.
    # Keep any run crossing the mid-line intact. The left anchors the old hue.
    result=[];start=0;left_lit=False;changed=False;previous=None
    for s,length in runs:
        if start<LEDS//2 and s!="#000000":
            left_lit=True
        role=features.get("layer_entry")
        alt=(role_color(s,role) if role in ROLE_HUE else _alt(s)) if start>=LEDS//2 else s
        if previous==alt: # would merge neighbouring RLE records
            return None
        result.extend([alt]*length)
        changed|=alt!=s
        previous=alt;start+=length
    return tuple(result) if left_lit and changed else None


# Whole-track editorial cues from the existing separated C map. "other" is
# melody/accompaniment, NOT a distinct synthesizer or guitar classifier.
ROLE_NAMES = dict(voice="Вокал", bass="Бас", drums="Барабаны", other="Мелодия", part="Новая часть", other_lift="Новый мелодический слой", voice_lift="Подъём вокала", bass_lift="Подъём баса")
ROLE_HUE = dict(voice=.81, bass=.69, drums=.08, other=.46, part=.91)
ROLE_WIDTH = dict(voice=65, bass=100, drums=130, other=85, part=100)


@lru_cache(maxsize=1024)
def role_color(value, role):
    """Permute existing digital channel values, preserving sum, peak and
    number of lit channels. No high-brightness additions or extra commands."""
    if role not in ROLE_HUE:
        return value
    rgb=tuple(bytes.fromhex(value[1:]))
    if sum(rgb)>7 or max(rgb)==min(rgb):
        return value
    h=ROLE_HUE[role]
    def score(v):
        hue=colorsys.rgb_to_hsv(*v)[0]
        return (abs((h-hue+.5)%1-.5), sum(abs(a-b) for a,b in zip(rgb,v)),v)
    return "#"+bytes(min(set(permutations(rgb)),key=score)).hex()


def entry_fill(value, f):
    """Only replace the color on an already-due native uniform fill.
    Keep ordinary hit/recovery brightness, but do not overwrite the original
    special phrase/blackout/gradient effects."""
    if not f.get("mapped") or not f.get("direct_fill") or f.get("ai_section") in _QUIET:
        return value
    if any(k in f for k in ("native_gradient","ai_fade","ai_relight","ai_gap","ai_fifth",
                            "ai_pair","ai_omit","ai_trail","ai_lattice","ai_sparse",
                            "ai_cool_tail","ai_blackout","ai_fill","ai_return","ai_relax")):
        return value
    tone=_tone(f)
    if tone is None:
        return role_color(value,f.get("layer_entry"))
    # The held role accent is blended into the continuous temperature by
    # selecting the warmer/cooler side of its current band, not an unrelated
    # fixed hue. Bass dipping remains on the original intensity envelope.
    role=f.get("layer_entry")
    if role=="voice": tone=max(tone,3)
    if role=="bass": tone=min(tone,1)
    if role=="other": tone=min(4,tone+1)
    return temperature_color(value,tone)


# Continuous musical temperature, based on *the whole recording*, not on
# instantaneous microphone input. All inputs are existing 20 ms map rows.
TONE_HUES = (.64,.73,.85,.97,.09)
TONE_NAMES = ("Холодный", "Прохладный", "Нейтральный", "Тёплый", "Янтарный")


class TonePlan:
    def __init__(self, frames, stems):
        self.values=[]
        if not frames or not stems:
            return
        raw=[]
        voice=[]
        n=min(len(frames),len(stems))
        for i in range(0,n,50):
            chunk=frames[i:min(n,i+50)]
            bands=[sum(x[k] for x in chunk)/len(chunk) for k in range(4,8)]
            centroid=sum(x[1] for x in chunk)/len(chunk)/255
            v=sum(x[0] for x in stems[i:min(n,i+50)])/len(chunk)/255
            low=bands[0]+bands[1]
            high=bands[2]+bands[3]
            # Relative spectral balance plus absolute spectral centroid and
            # vocal presence. This is not a vocal-pitch estimator.
            raw.append(.58*high/max(1,low+high)+.42*min(1,centroid*2.5))
            voice.append(v)
        ordered=sorted(raw)
        lo,hi=ordered[int(.1*(len(ordered)-1))],ordered[int(.9*(len(ordered)-1))]
        held=None; last_change=-10
        for i, x in enumerate(raw):
            window=raw[max(0,i-1):i+2]
            z=sum(window)/len(window)
            relative=max(0.,min(1.,(z-lo)/max(.12,hi-lo)))
            v=sum(voice[max(0,i-1):i+2])/len(window)
            warmth=max(0.,min(1., .48*z+.52*relative+.14*v))
            band=min(4,int(warmth*5))
            if held is None or (band!=held and (i-last_change>=2 or abs(band-held)>=2)):
                held=band;last_change=i
            self.values.append(held)

    def at(self,t):
        return self.values[min(len(self.values)-1,max(0,t//100))] if self.values else None


@lru_cache(maxsize=2048)
def temperature_color(value, tone):
    if type(tone) is not int or not 0<=tone<len(TONE_HUES):
        return value
    rgb=tuple(bytes.fromhex(value[1:]))
    if sum(rgb)>7 or max(rgb)==min(rgb):
        return value
    # Give the renderer the nearest hue at the same digital intensity.
    # Identical channel values can limit available hue at low brightness.
    h=TONE_HUES[tone]
    def score(v):
        return (abs((h-colorsys.rgb_to_hsv(*v)[0]+.5)%1-.5),
                sum(abs(a-b) for a,b in zip(rgb,v)),v)
    return "#"+bytes(min(set(permutations(rgb)),key=score)).hex()


def _tone(f):
    band=f.get("tone_band")
    if type(band) is not int or not 0<=band<=4:
        return None
    # Only use accepted mapped bass events to alter the tone of the
    # original dip/recovery. Never create a new rhythm event or brightness.
    if (f.get("kick_age",1000)<30 and f.get("stem_low",0)>.28
            and f.get("bass_attack",0)>.18):
        return max(0,band-1)
    return band


def _protected_color(f):
    return (not f.get("mapped") or not f.get("direct_fill") or
            f.get("ai_section") in _QUIET or any(k in f for k in
            ("native_gradient","ai_fade","ai_relight","ai_gap","ai_lattice",
             "ai_sparse","ai_cool_tail","ai_blackout","ai_return","ai_relax")))


def tone_zones(pixels,f,*,allow_uniform=False):
    """Colour existing lit groups. Encoded intensity, darkness mask and RLE
    boundaries remain unchanged for existing bulk uploads. In a confirmed
    quiet slot, use 4–6 wide blocks, never 200 alternating BLE records."""
    tone=_tone(f)
    if tone is None or _protected_color(f) or len(pixels)!=LEDS:
        return None
    p=tuple(pixels)
    runs=[(s,len(list(g))) for s,g in groupby(p)]
    if any(sum(bytes.fromhex(s[1:]))>7 for s,_ in runs):
        return None
    # Shift cold bass vs warm high / vocal within adjacent colour groups.
    # Use one, two, or three contiguous logical groups based on arrangement.
    role=f.get("layer_entry")
    pattern=2 if role=="drums" or "ai_pair" in f else 3 if role=="bass" or "ai_omit" in f else 1
    alt_tone= min(4,tone+2) if tone<=2 else max(0,tone-2)
    def accent(s):
        a=role_color(s,role) if role in ROLE_HUE else temperature_color(s,alt_tone)
        return a
    if len(runs)==1:
        if not allow_uniform:
            return None
        s=p[0]; a=temperature_color(s,tone);b=accent(s)
        if a==b:b=s if s!=a else temperature_color(s,alt_tone)
        if a==b:return None
        # 1:1, 2:1, or 3:1 alternation of broad logical blocks, max 6 runs.
        widths={1:(1,1,1,1,1,1),2:(2,1,2,1),3:(3,1,3,1)}[pattern]
        out=[];pos=0;total=sum(widths)
        for j,w in enumerate(widths):
            end=round(LEDS*(sum(widths[:j+1]))/total)
            out.extend([a if j%2==0 else b]*(end-pos));pos=end
        return tuple(out)
    out=[];lit=0;previous=None
    for s,length in runs:
        if s=="#000000":
            v=s
        else:
            v=temperature_color(s,tone) if (lit//pattern)%2==0 else accent(s)
            lit+=1
        # Preserve the exact RLE topology including boundary mask.
        if v==previous:
            return None
        previous=v;out.extend([v]*length)
    return tuple(out) if tuple(out)!=p else None


def quiet_bulk_slot(f, latency, age, already_sent, last_gap):
    """Only compact spatial frames can substitute a native uniform fill.
    Unknown link: one trial in a >=3 second protected gap. Known link:
    reserve >2x measured bulk time plus producer and recovery margin."""
    if not already_sent or _protected_color(f) or age>.20 or last_gap<1.2:
        return False
    if any(f.get(k) for k in ("impact","drum","lit","whole","hold","reserve_bass","ai_strong","ai_cut")):
        return False
    if any(k in f for k in ("ai_pair","ai_fifth","ai_omit","ai_trail","ai_drum","ai_snare","ai_fill")):
        return False
    if not all(_time(f.get(k)) for k in ("kick_age","next_kick","ai_age","ai_left")):
        return False
    if latency is not None and latency>.40:
        return False
    required=3.0 if latency is None else max(.95,2.5*latency+.35)
    return (f["kick_age"]>=65 and f["next_kick"]>=100*(required+age)
            and f["ai_age"]>=.65 and f["ai_left"]>=required+age)
