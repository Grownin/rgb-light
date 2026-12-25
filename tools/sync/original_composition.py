"""Optional spatial art on original quantized C frames, not a new renderer.

The original frame is authoritative for scheduling, global rhythm, and most
pixels' color. Patterns use 12 logical blocks for compact bulk; original
physical pixel patterns keep their existing mask and RLE boundaries.
"""
from itertools import groupby
from math import cos, isfinite, pi
from functools import lru_cache
from color_zones import role_color, temperature_color, calibrated_ink, _alt

LEDS=200
NEVER=("native_gradient","ai_fade","ai_relight","ai_blackout","ai_cool_tail")
CALM={"intro","outro","bridge","break","quiet","verse","inst"}
PATTERN_NAMES={"pairs":"Две через две","steps":"Одна через две","wave":"Мягкая волна",
               "fan":"Раскрытие","island":"Остров вокала","trail":"Путь баса",
               "seam":"Гармонический шов","embers":"Послесвечение",
               "keys":"Клавиши","layers":"Слои · пара из ручного теста",
               "layers-derived":"Слои · расчётные оттенки"}

# Centres and maximum spans in wire order, not physical room positions.
# Even with all four roles present, >=100 of 200 LEDs retain the old hue.
_INSTRUMENT_AREAS = dict(bass=(15, 39), other=(53, 79), voice=(88, 118), drums=(160, 180))
_INSTRUMENT_SPECIAL = ("ai_gap","ai_fade","ai_relight","ai_blackout","native_gradient",
                       "ai_sparse","ai_lattice","ai_pair","ai_omit","ai_trail",
                       "ai_fifth","ai_fill","ai_return","ai_relax","ai_entry",
                       "ai_snare","ai_drum","ai_cool_tail")
_INSTRUMENT_ACTIVE = ("drum","impact","lit","whole","hold","reserve_bass","ai_strong","ai_cut")


def _instrument_protected(f):
    # Protect the original onset through recovery. No new brightness,
    # firmware modes, route selection, metronome or event scheduler here.
    age,next_hit=f.get("kick_age"),f.get("next_kick")
    if not all(type(x) in (int,float) and isfinite(x) and x>=0 for x in (age,next_hit)):
        return True
    release=22 if age+next_hit<=72 else 31
    return (protected(f) or age<release or next_hit<20 or
            f.get("ai_section") in ("drop","silence","end","start") or
            any(x in f for x in _INSTRUMENT_SPECIAL) or
            any(f.get(x) for x in _INSTRUMENT_ACTIVE))


def _entries(f):
    return {e["role"]:e["kind"] for e in f.get("instrument_entrances",())
            if e.get("role") in _INSTRUMENT_AREAS and e.get("kind") in ("entry","lift")}


def _green(role, f, entrances):
    # "Warm" is just the greener side of a verified cool colour pair;
    # a more energetic chroma transition can sparingly move the other zone.
    spectrum=f.get("instrument_spectrum") or {}
    harmony=spectrum.get("harmony_change")
    if role=="bass":
        return False
    if role=="drums":
        return spectrum.get("high_balance",0.)>.62 and spectrum.get("warmth",0.)>.63
    if role=="voice":
        return True
    return (role in entrances or spectrum.get("warmth",0.)>=.53 or
            (type(harmony) in (int,float) and harmony>=.30))


def _instrument_ink(original, role, prefer_green, f, *, local=False):
    """Return the manual-test hue first; otherwise the old palette's
    digital equivalent. The latter is not physically verified."""
    tested=calibrated_ink(original,prefer_green,True)
    if tested!=original:
        return tested,False
    rgb=bytes.fromhex(original[1:])
    lit=sum(bool(c) for c in rgb)
    if max(rgb)==min(rgb) or (lit<2 and not local):
        return original,False
    r,g,b=rgb
    if g!=b:
        # Closest useful extension of the manual-test cold/green pair:
        # preserve red and rotate only the existing green/blue units.
        return "#"+bytes((r,b,g)).hex(),True
    derived=_accent(original,f|{"layer_entry":role})
    return derived,derived!=original


def _instrument_pattern(p,f):
    if _instrument_protected(f):
        return p,None
    layers=f.get("instrument_layers") or {}
    entries=_entries(f)
    areas=[]
    for role,(a,b) in _INSTRUMENT_AREAS.items():
        layer=layers.get(role) or {}
        if layer.get("active") is not True and role not in entries:
            continue
        # The role's 1.5s body controls width, not a note attack. Entrance
        # cues hold their full fixed band. Leave broad original background.
        trim=0 if role in entries or layer.get("body",0.)>=.32 else (b-a)//5
        areas.append((a+trim,b-trim,role,_green(role,f,entries)))
    if not areas:
        return p,None
    rs=runs(p)
    derived=False
    if len(rs)==1:
        original=rs[0][0]
        # Keep the already opted-in quiet background dim, but perform no
        # fill→bulk conversion merely to send a single dimmer uniform ink.
        background=muted(original) if calm_wander(f) else original
        out=[background]*LEDS
        for a,b,role,warm in areas:
            value,is_derived=_instrument_ink(background,role,warm,f,local=True)
            out[a:b]=[value]*(b-a)
            derived|=is_derived
        if all(c==background for c in out):
            return p,None
    else:
        # Existing physical pattern: only transform a complete contained
        # run and keep every boundary (and every black pixel) in place.
        out=[]; i=0; prev=None
        for original,n in rs:
            value=original
            for a,b,role,warm in areas:
                if a<=i and i+n<=b:
                    value,is_derived=_instrument_ink(original,role,warm,f,local=True)
                    derived|=is_derived
                    break
            if prev==value:
                return p,None
            out.extend([value]*n); i+=n; prev=value
    target=tuple(out)
    return (target,"layers-derived" if derived else "layers") if target!=p else (p,None)


def protected(f):
    return (not f.get("mapped") or not f.get("direct_fill") or
            f.get("ai_section") in ("start","end","silence") or
            any(k in f for k in NEVER))


def pattern_at(f):
    """Select geometry using original C section, original reaction plan and
    measured stem presence; no new drum detector or synthetic beat clock."""
    if protected(f):
        return None
    role=f.get("layer_entry")
    if isinstance(role,str):role=role.removesuffix("_lift")
    kind=f.get("composition_kind","")
    section=f.get("ai_section")
    if "ai_pair" in f:return "pairs"
    if "ai_omit" in f:return "steps"
    if "ai_trail" in f:return "trail"
    if "ai_fifth" in f:return "fan"
    if role=="voice" or f.get("stem_voice",0)>.40:return "island"
    if role=="bass":return "trail"
    if role=="drums":return "pairs"
    if role=="other":return "keys"
    if section=="drop" or f.get("ai_gap",0)>.20:return "fan"
    if kind in ("orbit","waves","undertow"):return "wave"
    if kind=="afterglow":return "embers"
    if kind=="keys":return "keys"
    if kind in ("riff","metal") or f.get("stem_kit",0)>.45:return "steps" if kind=="riff" else "pairs"
    if kind=="lift" or section in ("chorus","solo"):return "fan"
    if f.get("stem_joint",0)>.30:return "layers"
    return "seam"


def runs(p):
    return [(c,len(list(g))) for c,g in groupby(p)]


@lru_cache(maxsize=256)
def muted(c):
    # A one-unit dim is the smallest useful digital change on this strip.
    # Do not introduce black cuts, change a black mask, or brighten a pixel.
    rgb=list(bytes.fromhex(c[1:]))
    if sum(rgb)<3:return c
    k=max(range(3),key=lambda i:rgb[i])
    rgb[k]-=1
    return "#"+bytes(rgb).hex()


def calm_wander(f):
    # Only the user's requested wandering background, not original
    # rhythmic accents, silence, drop curtain, or return/recovery.
    if protected(f) or (f.get("ai_section") not in CALM and
                        not (f.get("ai_section") in ("chorus","solo") and f.get("ai_power",1)<.35)):
        return False
    if f.get("composition_kind") not in ("orbit","waves","afterglow","undertow") and not f.get("ai_smooth_voice"):
        return False
    if any(k in f for k in ("ai_gap","ai_snare","ai_drum","ai_pair","ai_omit","ai_trail","ai_fifth","ai_sparse","ai_lattice","ai_fill","ai_entry")):
        return False
    if any(f.get(k) for k in ("drum","impact","lit","whole","hold","reserve_bass","ai_strong","ai_cut","ai_crest")):
        return False
    return (f.get("ai_age",0)>=1.5 and f.get("ai_left",0)>=1.5 and
            f.get("kick_age",0)>=120 and f.get("next_kick",0)>=150 and
            f.get("stem_kit",1)<.24 and f.get("ai_power",1)<.60)


def _accent(c,f):
    if c=="#000000":return c
    role=f.get("layer_entry")
    if isinstance(role,str):role=role.removesuffix("_lift")
    if role not in ("voice","bass","drums","other"):
        if f.get("stem_voice",0)>.40:role="voice"
        elif f.get("bass_attack",0)>.25 and f.get("stem_low",0)>.25:role="bass"
    if role in ("voice","other"):
        v=temperature_color(c,4 if role=="other" else 3)
    else:
        v=role_color(c,role) if role in ("bass","drums") else temperature_color(c,f.get("tone_band"))
    if v==c:
        v=_alt(c)
    if v==c:
        band=f.get("tone_band",2)
        v=temperature_color(c,0 if band>=2 else 4)
    return v


def _mask(pattern,z,n,phase,pivot):
    # The original color remains in at least half of all logical groups.
    if pattern=="pairs":return ((z//2+phase)%2)==1
    if pattern=="steps":return (z+phase)%3==2
    if pattern=="wave":return (z-pivot)%n<max(1,n//3)
    if pattern=="fan":return abs(z-(n-1)/2)<n/5
    if pattern=="island":return n//3<=z<n//3+max(1,n//3)
    if pattern=="trail":return (z-pivot)%n<max(1,n//4)
    if pattern=="embers":return z<n//4 or z>=n-n//4
    if pattern=="keys":return (z+phase)%4==0
    if pattern=="layers":return (z+phase)%3==0
    return z>=n-n//3


def composition(pixels,f,*,fine=False):
    """Return 200-code artistic target. For an existing physical pattern,
    recolor only complete original runs without changing RLE topology.
    For uniform fills provide compact 12-zone or full 200-pixel geometry.
    The original remains on >=half of lit pixels, modulo optional calm dim.
    """
    p=tuple(pixels)
    if len(p)!=LEDS or protected(f):
        return p,None
    if "instrument_layers" in f:
        novel, source = _instrument_pattern(p,f)
        if source:
            return novel,source
        # Keep the previous composition on an existing spatial mask or
        # when there is no useful independently coloured region. Existing
        # fast fill/crest/hard fades still belong to the original path.
        if len(set(p))==1 and any(f.get(k) for k in ("impact","drum","lit","whole")):
            return p,None
    pattern=pattern_at(f)
    if not pattern:
        return p,None
    rs=runs(p)
    if any(sum(bytes.fromhex(c[1:]))>7 for c,_ in rs):return p,None
    tick=max(0,float(f.get("position",0)))
    phase=int(f.get("composition_phase",0))%2
    # Slow geometric motion with deterministic history even on seeking.
    # Calm uses 24s cycle; livelier phrases use 12s, stepped by 1.5s.
    calm= f.get("ai_section") in CALM and f.get("stem_kit",1)<.30
    period=24 if calm else 12
    position=int(tick/1.5)*1.5
    if len(rs)==1:
        c=p[0]
        a=muted(c) if calm_wander(f) else c
        b=_accent(a,f)
        n=200 if fine and pattern in ("pairs","steps") else 12
        pivot=round((n-1)*(.5-.5*cos(2*pi*position/period)))
        out=[b if _mask(pattern,i*n//LEDS,n,phase,pivot) else a for i in range(LEDS)]
        if "instrument_layers" in f and all(x==a for x in out):
            return p,None  # Uniform calm dim remains a fast fill, not bulk.
        # Uneven 200/12 division can round pair counts above half by <=1 LED.
        return tuple(out),pattern
    lit_total=sum(length for c,length in rs if c!="#000000")
    lit_runs=sum(c!="#000000" for c,_ in rs)
    n=max(1,lit_runs)
    pivot=round((n-1)*(.5-.5*cos(2*pi*position/period)))
    used=0;lit=0;previous=None;out=[]
    for c,length in rs:
        v=c
        if c!="#000000":
            if _mask(pattern,lit,n,phase,pivot) and used+length<=lit_total//2:
                v=_accent(c,f)
                if v!=c:used+=length
            lit+=1
        if previous==v:return p,pattern
        out.extend([v]*length);previous=v
    return tuple(out),pattern


def extra_fill(c,f):
    # Even where BLE cannot afford separate regions, a *confirmed new
    # instrument layer* must have a visible cue on the existing fill path.
    # Retain the original color outside that held cue and all original
    # digital intensity during the cue, including the original drum dip.
    if "instrument_layers" in f:
        if _instrument_protected(f):
            return c
        base=muted(c) if calm_wander(f) else c
        entries=_entries(f)
        leading=f.get("layer_entry")
        role=leading.removesuffix("_lift") if isinstance(leading,str) else None
        if role in entries and role!="drums":
            # One calibrated tint on an already due uniform fill: no
            # compensatory brightness or transport command is introduced.
            # Uncalibrated codes keep the previous uniform-fill treatment;
            # no newly invented low-code hue or alternate command here.
            return _instrument_ink(base,role,_green(role,f,entries),f)[0]
        return base
    base=muted(c) if calm_wander(f) else c
    if protected(f) or any(k in f for k in ("ai_gap","ai_sparse","ai_lattice","ai_fill","ai_return","ai_relax","ai_entry")):
        return base
    role=f.get("layer_entry")
    if role in ("other_lift","voice_lift","bass_lift"):
        return temperature_color(base,4 if role=="other_lift" else 3 if role=="voice_lift" else 0)
    # Ordinary entrances on a quiet passage, without taking the base palette
    # over the rest of the track. Hold the same tint through intensity dips.
    if role in ("other","voice","bass") and f.get("stem_kit",1)<.32:
        return temperature_color(base,3 if role in ("other","voice") else 0)
    return base


def slot(f,latency,age,previous,elapsed,*,fine=False):
    """Use only original due ticks and leave room for the original pulse.
    Compact packet count <=12. Fine pattern needs measured equally large
    bulk transfer; never test a big new upload during drums."""
    if not previous or protected(f) or age>.20 or elapsed<.7:
        return False
    if any(f.get(k) for k in ("drum","impact","lit","whole","hold","reserve_bass","ai_strong","ai_cut","ai_crest")):
        return False
    if any(k in f for k in ("ai_snare","ai_drum","ai_pair","ai_fifth","ai_omit","ai_trail","ai_sparse","ai_lattice","ai_fill","ai_entry")):
        return False
    if f.get("kick_age",0)<65 or f.get("ai_age",0)<.65:return False
    if latency is None:
        if fine:return False
        need=3.
    else:
        if latency>.40 and not fine:return False
        if fine and latency>1.2:return False
        need=max(2.5,2.5*latency+.5) if fine else max(.85,2.5*latency+.28)
    return f.get("next_kick",0)>=100*(need+age) and f.get("ai_left",0)>=need+age


def quiet_trail(f):
    return ("ai_trail" in f and not protected(f) and
            f.get("ai_section")!="drop" and
            f.get("stem_kit",1)<.32 and f.get("ai_power",1)<.70 and
            f.get("kick_age",0)>=65 and f.get("next_kick",0)>=80 and
            not any(f.get(k) for k in ("impact","drum","whole","hold","ai_strong","ai_cut")))


def dim_trail(pixels,base_colors,f):
    """The legacy traveling bass supplies its own colors after the original
    painter. On calm parts only, cap that trail to the ORIGINAL scene's
    digital brightness. Retain its positions and never brighten a pixel."""
    if not quiet_trail(f):return tuple(pixels)
    if "instrument_layers" in f and any(
            k!="ai_trail" and k in f for k in _INSTRUMENT_SPECIAL):
        return tuple(pixels)
    cap=max(1,max((sum(bytes.fromhex(c[1:])) for c in base_colors),default=1))
    def lower(c):
        rgb=list(bytes.fromhex(c[1:]))
        budget=sum(rgb)
        if budget<2:return c
        target=min(budget-1,cap)
        while sum(rgb)>target:
            rgb[max(range(3),key=lambda k:rgb[k])]-=1
        return "#"+bytes(rgb).hex()
    return tuple(lower(c) for c in pixels)


def fast_compact(samples, f, age):
    """Strict adaptive fast path: only after 3 recent actual compact
    transmissions fit comfortably inside the original 100ms fill interval.
    No new send times, and never for special firmware or phrase fades.
    A single slow sample immediately disables this path."""
    return (len(samples)>=3 and max(samples)<=.075 and age<=.075
            and not protected(f) and not any(k in f for k in
            ("ai_gap","ai_sparse","ai_lattice","ai_fifth","ai_pair","ai_omit","ai_trail","ai_snare","ai_fill","ai_entry")))


def entrance_slot(f, latency, age, previous, elapsed):
    """A sustained newly arriving layer can use a compact accent between
    ordinary beats, after the old release. Only a recently measured compact
    latency qualifies. No change to beat/dip route, no unmeasured trial."""
    role=f.get("layer_entry")
    if "instrument_layers" in f:
        if _instrument_protected(f) or "lift" not in _entries(f).values():
            return False
    elif not isinstance(role,str) or not role.endswith("_lift"):
        return False
    if not previous or latency is None or not 0<latency<=.22 or age>.10 or elapsed<1.1:
        return False
    if protected(f) or any(k in f for k in ("ai_gap","ai_snare","ai_drum","ai_fill","ai_return","ai_relax","ai_entry","ai_fifth","ai_pair","ai_omit","ai_trail")):
        return False
    if any(f.get(k) for k in ("drum","impact","lit","whole","hold","reserve_bass","ai_strong","ai_cut","ai_crest")):
        return False
    # Standard old C dense release finishes near 22–31 cs. Reserve the
    # measured bulk duration, jitter margin and an independent fill slot.
    need=1.5*latency+.11+age
    return f.get("kick_age",0)>=31 and f.get("next_kick",0)>=100*need and f.get("ai_left",0)>=need


def recovery_slot(f, bulk, fill, age, previous, elapsed):
    """Fit broad geometry *after* the original recovery, before the next
    scheduled kick. Measured 12-run cost ~200ms, native fill ~40ms.
    Skip if the current beat has not completely released or a phrase
    accent/native special is active. No additional commands."""
    if (not previous or bulk is None or fill is None or bulk>.25 or fill>.08
            or age>.09 or elapsed<.48 or protected(f)):
        return False
    if any(k in f for k in ("ai_gap","ai_snare","ai_drum","ai_fill","ai_return",
                            "ai_relax","ai_entry","ai_fifth","ai_pair","ai_omit","ai_trail","ai_lattice","ai_sparse")):
        return False
    if any(f.get(k) for k in ("drum","impact","lit","whole","hold","reserve_bass","ai_strong","ai_cut","ai_crest")):
        return False
    k,n=f.get("kick_age",0),f.get("next_kick",0)
    release=22 if k+n<=72 else 31
    need=bulk+max(.075,1.8*fill+.025)+age
    return k>=release and n>=100*need and f.get("ai_left",0)>=need


def hold_same_intensity(old,new,f,remaining):
    if remaining<=0 or protected(f) or f.get("kick_age",0)<32 or f.get("next_kick",0)<20:
        return False
    if any(f.get(k) for k in ("impact","drum","lit","whole","hold","reserve_bass","ai_strong","ai_cut","ai_crest")):
        return False
    if any(k in f for k in ("ai_gap","ai_snare","ai_drum","ai_fill","ai_entry","ai_return","ai_relax","ai_fifth","ai_pair","ai_omit","ai_trail")):
        return False
    a,b=bytes.fromhex(old[1:]),bytes.fromhex(new[1:])
    return sum(a)==sum(b) and max(a)==max(b)
