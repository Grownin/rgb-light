"""Additional pilot cues. Time in the feature map is measured in 10 ms ticks."""
from bisect import bisect_right
from math import cos, pi, sin

from pilot_passages import attacks, tint


def smooth(v):
    v = max(0.,min(1.,v))
    return v*v*(3-2*v)


def mix(a,b,t):
    return tuple(x+(y-x)*t for x,y in zip(a,b))


# Feature column, local percentile and minimum gap. Treble/melodic events
# only highlight part of the strip. They cannot trigger full-strip pulses.
BANDS = {
    "steps":(2,.67,38), "build":(0,.73,31),
    "waves":(2,.68,65), "orbit":(2,.72,70), "metal":(3,.75,54),
    "climb":(3,.8,60), "lift":(2,.76,55), "finale":(2,.72,52),
    "undertow":(2,.68,65), "height":(3,.78,60), "keys":(2,.64,54),
    "brass":(3,.62,54), "kit":(3,.75,55), "vocal":(2,.8,60),
    "fill":(0,.74,40), "rush":(3,.72,60), "strings":(3,.72,48),
    "ivory":(4,.72,60), "riff":(4,.7,52),
}
FAST = {"keys","brass","kit","ivory","rose"}


class Layers:
    def __init__(self,data,style):
        self.sections=[]
        self.details=data.get("details",[])
        self.regions={k:style.get(k,[]) for k in ("gentle","regional","shorten","breath_tail")}
        self.accents=[]
        if style.get("vocal_accents"):
            # Short bursts with a strong midrange attack and little cymbal noise.
            for t,q in attacks(self.details,0,len(self.details)*2,(2,.94,155)):
                mid,treble=self.details[t//2+2][2:4]
                r=data["frames"][t//2+2]
                if mid>=90 and mid>treble*.86 and r[6]>95 and q>.84:
                    self.accents.append(t)
        for start,end,kind in style.get("layers",[]):
            a,b = round(start*100),round(end*100)
            notes = attacks(self.details,a,b,BANDS[kind]) if kind in BANDS else []
            self.sections.append((a,b,kind,notes))
            if kind=="climb":
                # The end of this build has cymbal energy but very little sub.
                peak=max(range(max(a//2,b//2-140),b//2),key=lambda i:self.details[i][3])
                self.crest=2*peak-4

    def prepare(self,ticks):
        # Detect genuine secondary strikes suppressed by the global flash gate.
        # A second, local dip moves to the opposite half of the strip.
        for a,b,kind,notes in self.sections:
            if kind not in ("pairs","climb","return","lift","finale"):
                continue
            notes.clear()
            for t,q in attacks(self.details,a,b,(0,.79,26)):
                j=bisect_right(ticks,t)
                if (j and 26<=t-ticks[j-1]<40 and
                        (j==len(ticks) or ticks[j]-t>=36) and q>.65):
                    notes.append((t,q))

    def apply(self,t,f):
        for key,ranges in self.regions.items():
            if any(a*100<=t<b*100 for a,b in ranges):
                f[key]=True
        f["light_tick"]=t
        if self.accents:
            i=bisect_right(self.accents,t)
            if i and t-self.accents[i-1]<44:
                f["mid_lift"]=1-smooth((t-self.accents[i-1]-10)/34)
        for a,b,kind,notes in self.sections:
            if not a<=t<b:
                continue
            progress=(t-a)/(b-a)
            f.update(layer=kind,layer_age=(t-a)/100,layer_end=(b-t)/100,progress=progress)
            if kind in FAST:
                f["stride"]=1
            if kind=="climb":
                f["crest_delta"]=(t-self.crest)/100
            idx=bisect_right(notes,(t,2.))
            if kind=="steps":
                f.update(stride=3,white_gap=1+(idx-1)%2 if idx else 0)
            attack,q = notes[idx-1] if idx else (-1000,0.)
            dt=t-attack
            release=20 if kind in ("pairs","return","climb","lift","finale") else 49
            f.update(detail=q*(1-smooth((dt-12)/release)),detail_number=idx)
            if kind=="waves":
                # A travelling swell ends at the actual tonal crest.
                future=notes[idx][0] if idx<len(notes) else b
                f["swell"]=smooth(1-(future-t)/88)
            if kind=="build" and 0<=dt<28 and f["kick_age"]-dt>=29 and f["next_kick"]+dt>=29:
                f["extra"]=q*(1-smooth((dt-10)/18))
            return


    def finish(self,frame,f):
        """Keep small accents local and let the quiet passages change hue only."""
        if not any(f.get(k) for k in ("gentle","regional","shorten","mid_lift")):
            return frame
        out=[]
        for i,rgb in enumerate(frame):
            level=max(rgb)
            if f.get("gentle"):
                level=.73
            elif f.get("regional"):
                # Alternate a third of the strip. The global light never cuts.
                active=i%3==((f["light_tick"]-f["kick_age"])//37)%3
                level=.8-(.8-level)*(.94 if active else .10)
            if f.get("shorten"):
                level=.43+(level-.43)*(1-smooth((f["kick_age"]-8)/12))
            if f.get("mid_lift") and i%3==1:
                level+=.5*f["mid_lift"]*(1-level)
            out.append(tint(rgb,level))
        return out


def paint_layer(frame,f):
    k=f.get("layer")
    if not k:
        return frame
    age,end,p=f["layer_age"],f["layer_end"],f["progress"]
    detail=f["detail"]
    kick=1-smooth((f["kick_age"]-10)/(18-3*f.get("genre_drums",1.)))
    phase=f["detail_number"]
    output=[]
    for j,base in enumerate(frame):
        x=j/(len(frame)-1)
        rgb,level=base,max(base)
        if k in ("waves","bridge","amber","cool"):
            # An orange ramp is a single warm hue, without green zones.
            warm=(1.,.22+.36*x,0.)
            cold=(0.,.28+.62*x,1.)
            if k=="waves":
                swell=f["swell"]
                w=.5+.5*cos(pi*x+age*.56)
                rgb=(0.,.1+.86*w,1.-.58*w)
                level*=.68+.32*max(w*swell,detail)
            elif k=="bridge":
                rgb=mix(cold,(0.,0.,1.),smooth(2*p))
                rgb=mix(rgb,warm,smooth(2*p-1))
            elif k=="amber":
                rgb=(1.,.22+.42*(.5+.5*sin(age*.46+3*x)),0.)
            else:
                rgb=cold
        elif k=="afterglow":
            rgb=(0.,.22+.46*x,1.)
            level=.72*(1-smooth(age/1.85))+.27*smooth((age-2.5)/2.5)
            if f.get("breath_tail"):
                level+=.19*(.5+.5*cos(2*pi*age/2.35))*smooth(age/.8)*smooth(8-age)
                level=max(.14,level)
        elif k=="orbit":
            arc=(.5+.5*cos(2*pi*(x-age*.35)))**3
            rgb=(0.,.32+.65*arc,1.)
            breathing=.5-.5*cos(2*pi*age/3.2)
            level=.26+.22*breathing+.19*arc
        elif k in ("pairs","climb","return","lift","finale"):
            if k=="climb":
                rgb=(1.,0.,.95-.82*p)
                level=(.69+.31*p)*(1-.78*kick)
                delta=f["crest_delta"]
                if -.68<delta<0:
                    level*=1-.74*smooth((delta+.68)/.68)
                elif 0<=delta<.95:
                    rgb=(1.,0.,.73-.52*smooth(delta/.95))
                    level=1.-.3*smooth(delta/.95)
            if k=="return":
                rgb=(0.,.24+.75*x,1.)
                level=.96-.73*kick
            if k in ("lift","finale"):
                wave=.5+.5*cos(x*5-age*2)
                rise=smooth((age-6)/2) if k=="lift" else 1.
                rgb=(1.,0.,.15+.67*wave*(1-.55*rise))
                level=(.86+.14*rise)-.68*kick
            if detail and (j<6)==bool(phase%2):
                level*=1-.82*detail
        elif k=="blackout":
            rgb=(0.,.14+.82*x,1.-.6*x)
            level=.84*smooth((age-1.45-.56*x)/1.7)
        elif k=="steps":
            rgb,level=(1.,0.,.68),.42
        elif k=="quick":
            rgb=(0.,.38+.56*x,1.)
            level=.32+.67*(1-smooth((f["kick_age"]-8)/12))
        elif k=="build":
            ramp=smooth(p)
            rgb=(.43+.57*ramp,0.,1.-.56*ramp)
            level=.26+.24*ramp+(.48+.02*ramp)*kick
            if (j+phase)%2==0:
                level+=.42*f.get("extra",0.)
        elif k=="rose":
            rgb,level=(1.,0.,.7),.4*(1-smooth(age/.9))
        elif k=="undertow":
            rgb=(0.,.35+.55*x,1.)
            level=.24+.34*kick+.26*detail*(.5+.5*cos(6*x-age*2))
        elif k in ("depth","height"):
            wave=.5+.5*cos(2*pi*abs(x-.5)-age*2)
            if k=="depth":
                rgb=(0.,.24+.7*wave,1.)
                level=.22+.74*kick+.14*wave
            elif j%3==1:
                rgb=(1.,0.,.27+.65*detail)
                level=max(level,.32+.6*detail)
        elif k in ("keys","brass","kit","metal","vocal","fill","rush","strings","ivory","riff"):
            selected=(j+phase)%3!=0
            if k=="keys":
                rgb=(1.,0.,.66)
                level=.23+.76*detail if selected else .21
            elif k in ("brass","strings","ivory","riff"):
                rgb={"brass":(.45,0.,1.),"strings":(.72,0.,1.),
                     "ivory":(1.,1.,1.),"riff":(.55,0.,1.)}[k]
                level=.23+.77*detail if selected else .32
                if k=="riff":
                    level=max(level,.28+.68*kick)
            elif k=="metal":
                if selected:
                    rgb=(0.,.75,1.)
                    level=max(.3+.7*detail,level*.62)
            elif k=="vocal":
                rgb=(1.,0.,.22+.32*x)
                level=.24+.76*max(kick,detail if selected else 0.)
            else:
                rgb=(.5+.45*x,0.,1.)
                level=.27+.73*kick
                if selected:
                    level=max(level,.22+.68*detail)
        elif k=="weight":
            # Preserve Eat You Alive's exact beat map and palette. At 2%
            # the base falls from three units to two and a kick still uses five.
            level=.42+.58*smooth((level-.58)/.42)
            if f["section_peak"]:
                level=max(level,.42+.58*kick)
        elif k=="rest":
            level=.37
        output.append(tint(rgb,level))
    return output
