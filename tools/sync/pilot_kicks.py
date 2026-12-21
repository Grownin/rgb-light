"""Find a single attack for each prominent kick, independently of the beat grid."""
from statistics import mean


def percentile(values,p):
    return sorted(values)[int(p*len(values))]


def kick_map(rows):
    """Return (time in 10 ms ticks, confidence, section accent) per candidate.

    Frames contain square-root band magnitudes. Compare the leading edge to
    both the nearby arrangement and the track so quiet drones cannot self-normalize.
    """
    if len(rows)<24:
        return []
    sub,bass,energy = ([r[k] for r in rows] for k in (4,5,0))
    gs,gb = max(45,percentile(sub,.99)),max(60,percentile(bass,.99))
    loud = max(8,percentile(energy,.86))
    upper = [r[6]+r[7] for r in rows]
    rise = [sub[i]-sub[max(0,i-4)] for i in range(len(rows))]
    candidates = []
    for i in range(7,len(rows)-8):
        if rise[i]<.14*gs or rise[i]!=max(rise[i-3:i+4]) or rise[i]==rise[i-1]:
            continue
        x = max(sub[i:i+5])
        y = max(bass[i-3:i+3])
        if x<.48*gs or y<.4*gb:
            continue
        a = min(sub[i-6:i-2])
        b = min(bass[i-7:i-1])
        u,v = 1-a/x,1-b/y
        lo,hi = max(0,i-150),i+151
        local_s = max(sub[lo:hi])
        local_b = max(bass[lo:hi])
        # A sustained sub impact can take 200 ms to crest. Mark the initial
        # rise only, provided the preceding floor was low and stable.
        isolated = (u>.46 and x>.57*gs and max(sub[max(0,i-20):i-4])<.68*x
                    and mean(sub[i+2:i+8])>.70*x and x>.63*y
                    and (x>.69*gs or y<.75*gb))
        body = (x>=.74*local_s and y>=.72*local_b and y>=.54*gb and
                x>=.53*gs and x*gb>=.72*y*gs and u>.21 and v>.12 and
                (x>=.87*gs or (x>=.76*gs and y>1.38*x and u>.23)
                 or (u>.57 and y>1.38*x and y<.72*gb)))
        if not isolated and not body:
            continue
        quality = min(1.,.36*x/local_s+.24*y/local_b+.54*u+.34*v)
        if isolated:
            quality = max(.92,quality)
        if quality<.66:
            continue
        # Locate the beginning of the transient instead of the bass maximum.
        j = i-4
        while j<i and sub[j]<a+.30*(x-a):
            j+=1
        before = mean(energy[max(0,j-65):j-3] or [0])
        after = mean(energy[j:j+32])
        jump = (after-before)/loud
        # Score the return after a rest locally. A quiet reprise can be the
        # strongest change in the passage even if the outro is much louder.
        floor = max(sub[max(0,j-64):j-4] or [0])/x
        opening = mean(upper[j:j+15])-mean(upper[max(0,j-100):j] or [0])
        accent = max((1-floor) if floor<.45 else 0.,
                     jump if after>.68*loud else 0.,
                     opening/150 if after>.62*loud and jump>-.07 else 0.)
        candidates.append((2*j,round(255*quality),round(255*min(1.,accent))))
    hits = []
    for t,q,accent in candidates:
        if hits and t-hits[-1][0]<17:
            continue
        hits.append((t,q,accent))
    return hits


def schedule(candidates,sensitivity):
    """Reserve a complete rise and fall. Skip a weaker lead-in before a section peak."""
    threshold = 212-.66*sensitivity
    prominent = [(t,c) for t,q,c in candidates if q>=threshold and c>=48]
    peaks = set()
    for t,c in sorted(prominent,key=lambda pair:-pair[1]):
        if all(abs(t-other)>=650 for other in peaks):
            peaks.add(t)
    selected = [(t,q,t in peaks) for t,q,c in candidates if q>=threshold]
    result = []
    last_full = -1000
    for i,(t,q,accent) in enumerate(selected):
        if result and t-result[-1][0]<40:
            continue
        full = accent and t-last_full>=650
        if not full and i+1<len(selected):
            future,_,strong = selected[i+1]
            if strong and future-last_full>=650 and future-t<40:
                continue
        if full:
            last_full = t
        result.append((t,full))
    return result


def refine_kicks(rows, spectra, events):
    """Recover percussion masked by sustained bass in the same broad band.

    Subtract the local bed bin-by-bin (100 ms before, 120 ms after).
    Complement the existing detector only where a run of similar attacks
    supports a missing kick. No extrapolation from BPM.
    """
    if len(rows)<30:
        return events
    flux = []
    for i,row in enumerate(spectra):
        before = spectra[max(0,i-5)]
        after = spectra[min(len(spectra)-1,i+6)]
        delta = [max(0.,v-.75*a-.25*b) for v,a,b in zip(row,before,after)]
        flux.append(sum(x*x for x in delta)**.5)
    gs = max(55,percentile([r[4] for r in rows],.99))
    gb = max(65,percentile([r[5] for r in rows],.99))
    reference = max(100,percentile(flux,.99))
    probes = []
    for i in range(7,len(rows)-7):
        power = flux[i]
        if power<.24*reference or power!=max(flux[i-5:i+6]):
            continue
        x = max(r[4] for r in rows[i-2:i+4])
        y = max(r[5] for r in rows[i-2:i+3])
        if x<.65*gs or y<.66*gb:
            continue
        sub_attack = max(r[8] for r in rows[i-5:i+1])
        # Repeated sub attacks above a tonal bass bed need not raise its RMS.
        on_bed = sub_attack>125 and y>1.3*x and x>.72*gs
        prominent = power>=.70*reference and (x>.85*gs or y>.90*gb)
        if prominent or on_bed:
            probes.append((i*2-4,power))
    result = list(events)
    for k,(tick,power) in enumerate(probes):
        if any(abs(tick-t)<17 for t,_,_ in events):
            continue
        nearby = sum(.60*power<=v<=1.6*power and 24<=abs(t-tick)<=210
                     for t,v in probes[max(0,k-10):k+11])
        if nearby<3:
            continue
        # Only displace a weaker, non-accented neighbour on strong evidence.
        close = [(t,q,a) for t,q,a in result if abs(t-tick)<40]
        if close:
            if power<.70*reference or any(a>=48 or q>=230 for t,q,a in close):
                continue
            result = [e for e in result if e not in close]
        result.append((tick,min(245,round(174+60*power/reference)),0))
    return sorted(result,key=lambda item:item[0])


def style_events(data,style,passages=None):
    """Manual art direction is separate from the measured, reusable features."""
    events = data.get("refined",data["kicks"]) if style.get("refine",True) else data["kicks"]
    if passages is not None:
        events = passages.events(events)
    muted = style.get("mute_peaks",[])
    cues = style.get("peak_near",[])
    if not events or not (muted or cues):
        return events
    # A cue can promote an observed kick, never synthesize one in silence.
    times = [t for t,q,_ in events if q>=179]
    peaks = set()
    for cue in cues:
        close = [t for t in times if abs(t-100*cue)<=200]
        if close:
            peaks.add(min(close,key=lambda t:abs(t-100*cue)))
    result = []
    for t,q,level in events:
        if any(a*100<=t<b*100 for a,b in muted) or any(abs(t-p)<650 for p in peaks):
            level = 0
        result.append((t,q,255 if t in peaks else level))
    return result
