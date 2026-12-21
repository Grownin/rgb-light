"""Track-specific direction, aligned to audio. All internal times are 10 ms ticks."""
from bisect import bisect_right

# Feature column, local quantile and minimum separation in centiseconds.
VOICES = {
    "fall": (2,.86,100), "percussion": (0,.76,40), "deep": (1,.92,68), "summit": (0,.79,40),
    "drive": (0,.78,40), "synth": (2,.80,55), "riser": (2,.88,85),
    "swell": (2,.60,60), "piano": (2,.85,105), "cymbal": (3,.72,85),
    "shimmer": (3,.78,80), "guitar": (4,.83,88), "slow": (4,.84,70),
}
SPARSE = {"pink":2,"piano":2,"embers":2,"cymbal":2,"shimmer":2,"guitar":3}
NO_DRUMS = {"pink","piano","embers","cymbal","guitar","fall","cut","rest","swell","riser"}


def boundary(rows,seconds,direction):
    """Pick a sustained change within two seconds of the listener's estimate."""
    center = round(seconds*50)
    if center<25 or center>=len(rows)-25:
        return center*2
    def level(i):
        return rows[i][0]+.65*rows[i][4]+.25*rows[i][6]
    def change(i):
        jump = sum(level(i+j)-level(i-j-1) for j in range(25))/25
        return direction*jump-.12*abs(i-center)
    i = max(range(max(25,center-100),min(len(rows)-24,center+101)),key=change)
    return 2*(i if change(i)>10 else center)


def attacks(details,start,end,spec):
    band,quantile,spacing = spec
    a,b = max(0,start//2),min(len(details),end//2)
    values = [x[band] for x in details[a:b]]
    peaks = []
    for j,v in enumerate(values):
        if v<4 or v!=max(values[max(0,j-6):j+7]):
            continue
        local = sorted(values[max(0,j-150):j+151])
        ref = local[int(.98*len(local))]
        if v<max(local[int(quantile*len(local))],.46*ref):
            continue
        tick = max(start,2*(j+a)-4)
        peaks.append((tick,v/max(1,ref)))
    picked = []
    for t,q in sorted(peaks,key=lambda p:-p[1]):
        if all(abs(t-old)>=spacing for old,_ in picked):
            picked.append((t,min(1.,q)))
    return sorted(picked)


class Passages:
    def __init__(self,data,style):
        self.parts = []
        rows = data["frames"]
        for start,end,kind in style.get("passages",[]):
            a,b = round(100*start),round(100*end)
            if kind in ("fall","pink","low","cut","embers","piano"):
                a = boundary(rows,start,-1)
                if kind in ("cut","pink","low"):
                    b = boundary(rows,end,1)
            if kind in ("crest","turn","summit"):
                a = boundary(rows,start,1)
                if kind=="crest":
                    nearby = [t for t,q,_ in data["kicks"] if abs(t-start*100)<=200 and q>=179]
                    if nearby:
                        a = min(nearby,key=lambda t:abs(t-start*100))
            if self.parts and a<self.parts[-1][1]:
                # An audio boundary overrides the rough end of the preceding cue.
                low,_,old,notes = self.parts[-1]
                if a>low:
                    self.parts[-1] = (low,a,old,[hit for hit in notes if hit[0]<a])
                else:
                    continue
            if b<=a:
                continue
            hits = attacks(data["details"],a,b,VOICES[kind]) if kind in VOICES else []
            self.parts.append((a,b,kind,hits))
        self.leads = style.get("lead",[])
        self.sparse_spans = []
        for a,b,kind,_ in self.parts:
            if kind in SPARSE:
                if self.sparse_spans and self.sparse_spans[-1][1]==a:
                    a = self.sparse_spans.pop()[0]
                self.sparse_spans.append((a,b))

    def exclude_sparse(self,start,end):
        spans=[]
        for a,b in self.sparse_spans:
            if end<=a or b<=start:
                spans.append((a,b))
            else:
                if a<start:
                    spans.append((a,start))
                if b>end:
                    spans.append((end,b))
        self.sparse_spans=spans

    def part(self,t):
        return next((p for p in self.parts if p[0]<=t<p[1]),None)

    def ahead(self,t,normal,sparse):
        # Multi-block drawings take longer. Stop using their latency before
        # the next single-block scene so time cannot run backwards there.
        lead = normal
        # A change in drawing density must not skip a nearby transient. Enter
        # and leave a long upload gradually, including adjacent sparse scenes.
        for start,end in self.sparse_spans:
            at = t+normal
            if start<=at<end:
                ramp = min(at-start,end-at)//2
                lead += min(max(0,sparse-normal),ramp)
                break
        return lead+next((ticks for a,b,ticks in self.leads if a*100<=t<b*100),0)

    def events(self,events):
        result = list(events)
        for a,b,kind,hits in self.parts:
            if kind in NO_DRUMS or kind in ("deep","percussion","drive","summit"):
                result = [e for e in result if not a<=e[0]<b]
            if kind in ("percussion","deep","drive","summit"):
                for t,q in hits:
                    result.append((t,round(152+103*q),0))
            elif kind=="slow":
                for t,q in hits:
                    if all(abs(t-x[0])>=55 for x in result):
                        result.append((t,round(155+100*q),0))
        return sorted(result,key=lambda x:x[0])

    def apply(self,t,f):
        part = self.part(t)
        if not part:
            return
        start,end,kind,hits = part
        f.update(passage=kind,pass_time=(t-start)/100,remaining=(end-t)/100,
                 stride=SPARSE.get(kind,1),voice=0.)
        index=bisect_right(hits,(t,2.))
        if index:
            tick,q=hits[index-1]
            # A smooth, longer release leaves time to transmit sparse frames.
            length = 95 if kind in SPARSE else 65
            if kind=="swell":
                length=75
            u = min(1.,max(0.,(t-tick-14)/length))
            f["voice"] = (.45+.55*q)*(1-u*u*(3-2*u))
            if kind=="swell":
                f["voice"]*=min(1.,(t-tick+5)/19)
            if kind=="shimmer" and (f["kick_age"]-(t-tick)<40 or f["next_kick"]+t-tick<40):
                f["voice"] = 0.
        if kind in ("strong","punch","turn","crest","shimmer"):
            f["pilot_style"]="strong"
        if kind in ("drive","summit","synth","percussion"):
            f["still"] = False


def tint(rgb,level):
    scale = min(1.,max(0.,level))/max(.001,max(rgb))
    return tuple(x*scale for x in rgb)


def paint(frame,f):
    """Return a bounded 12-zone pattern. LED spacing is applied after quantization."""
    kind = f.get("passage")
    if not kind:
        return frame
    age = f["pass_time"]
    voice = f["voice"]
    pulse = max(0.,min(1.,(25-f["kick_age"])/16))
    out = []
    for i,c in enumerate(frame):
        x = i/(len(frame)-1)
        level=max(c)
        if kind=="embers":
            c,level=(0.,.38,1.),.32
        elif kind in ("pink","piano"):
            c=(1.,0.,.65)
            level=.38+.52*voice if kind=="piano" else .38+.22*max(0.,1-abs((age%2.8)-1.4))
        elif kind in ("cymbal","shimmer"):
            c=(.73,0.,1.)
            level=.35+.65*max(voice,pulse)
        elif kind=="guitar":
            c,level=(.52,0.,1.),.36+.64*voice
        elif kind=="swell":
            from math import cos
            c,level=(0.,.47+.46*cos(4.7*x-age*.42),1.),.61
        elif kind=="low":
            level=.63*level
        elif kind in ("fall","cut","rest","riser"):
            c=(0.,.25+.32*x,1.)
            level=.3+.27*voice
            if kind=="cut":
                level=.17
            if kind=="fall":
                level+=.14*min(1.,age/6)
        elif kind in ("punch","crest","turn"):
            # Preserve attacks at the current cap and deepen the valleys.
            c=(1.,0.,.14+.57*x) if kind=="crest" else c
            level=.29+.71*pulse if f["section_peak"] or i%4!=3 else .32+.32*pulse
            if f["section_peak"]:
                c=(1.,0.,.12)
            if kind=="turn" and age<.32:
                level=1.
        elif kind in ("synth","summit"):
            c=(1.,0.,.13+.57*x) if kind=="summit" else (.35+.52*voice,0.,1.)
            if kind=="summit":
                level=1.-.76*pulse
            elif i%3==0:
                level=min(1.,level*.65+.46*voice)
        elif kind=="slow":
            c=(.54,0.,1.)
            decay=max(0.,min(1.,(72-f["kick_age"])/55))
            level=.25+.75*decay*(1-.36*min(1.,age/10))
        out.append(tint(c,level))
    return out
