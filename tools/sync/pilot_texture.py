"""Continuous lighting for arrangements that grow out of a sustained tonal intro."""
from bisect import bisect_right
from math import cos, pi
from statistics import mean

from pilot_passages import attacks, tint
from pilot_kicks import percentile


def ease(x):
    x=max(0.,min(1.,x))
    return x*x*(3-2*x)


class Texture:
    def __init__(self,data):
        rows=data["frames"]
        detail=data["details"]
        # Half-second medians reject isolated notes. Detect sustained changes
        # against the preceding phrase independently in each frequency band.
        blocks=[]
        for i in range(0,len(rows),25):
            blocks.append([percentile([r[k] for r in rows[i:i+25]],.5)
                           for k in (0,4,5,6,7)])
        self.levels=[]
        self.entries=[]
        for i,row in enumerate(blocks):
            local=blocks[max(0,i-3):i+4]
            self.levels.append([mean(c) for c in zip(*local)])
            if i<10 or i+5>len(blocks):
                continue
            prev=list(map(mean,zip(*blocks[i-10:i])))
            future=list(map(mean,zip(*blocks[i:i+5])))
            score,k=max(((min(row[k],future[k])-prev[k])/threshold,k)
                        for k,threshold in enumerate((24,20,25,26,14)))
            if score>=1 and (not self.entries or i*50-self.entries[-1]>=650):
                self.entries.append(i*50)
        peaks=attacks(detail,0,len(detail)*2,(3,.82,36))
        self.hits=[]
        self.strength=[]
        for t,q in peaks:
            i=t//2+2
            high=detail[i][3]
            low=max(r[0] for r in detail[max(0,i-3):i+4])
            if high<65 or q<.55:
                continue
            # Require a simultaneous bass attack for a broad accent.
            self.hits.append(t)
            self.strength.append((low>=32 and high>=85,min(1.,high/110)*q))

        confirmed=[t for t,(wide,_) in zip(self.hits,self.strength) if wide]
        self.dense=[bisect_right(confirmed,t+500)-bisect_right(confirmed,t-500)>=4
                    for t in self.hits]

    def apply(self,t,f):
        i=min(t//50,len(self.levels)-1)
        a,b=self.levels[i],self.levels[min(i+1,len(self.levels)-1)]
        energy,sub,bass,mid,high=[x+(y-x)*ease(t%50/50) for x,y in zip(a,b)]
        n=bisect_right(self.entries,t)
        change=ease((t-self.entries[n-1])/210) if n else 1.
        j=bisect_right(self.hits,t)-1
        accent=0.
        wide=False
        if j>=0 and bass>78 and not f.get("smooth_intro"):
            wide,q=self.strength[j]
            wide=wide and self.dense[j]
            if self.dense[j]:
                q=min(1.,q*1.35)
            elif high<68 and mid>105:
                # Retain the vocal gradient over isolated percussion.
                q*=.18
            age=t-self.hits[j]
            strength=f.get("genre_drums",1.)
            accent=min(1.,q*(.7+.3*strength))*ease((bass-78)/18)*ease((age+4)/12)*(1-ease((age-11)/(28-3*strength)))
        f.update(texture=True,phase_light=t/100,shift=n-1+change,
                 foundation=ease((bass-65)/40),voice=ease((mid-74)/42),
                 air=ease((high-54)/30),weight=ease((energy-67)/26),
                 accent=accent,wide=wide,side=j%2,
                 fade=ease(t/190)*ease(energy/18))

    @staticmethod
    def paint(frame,f):
        if "treble_age" in f:
            # A flat, short trough is visible even with the 180 ms frame gate.
            x=.5+.5*cos(.42*f["phase_light"])
            level=.79-.38*(1-ease((f["treble_age"]-18)/30))
            return [tint((.22+.55*x,0.,1.),level)]*len(frame)
        if f.get("direct_fill"):
            # Avoid bulk uploads in the quiet passage. Slightly shift the
            # uniform hue over a phrase and give each low note one soft dip.
            hue=.86*cos(f["phase_light"]*.30+.34*f.get("phrase",0))
            rgb=(max(0.,hue),max(0.,-hue),1.)
            level=.66+.13*f["foundation"]-.32*(1-ease((f["bass_age"]-17)/48))
            return [tint(rgb,level)]*len(frame)
        out=[]
        for i in range(len(frame)):
            x=i/(len(frame)-1)
            phase=2*pi*x-.72*f["phase_light"]+2.5*f["shift"]
            wave=.5+.5*cos(phase)
            base=f["foundation"]
            # Travel through blue between violet and turquoise.
            hue=.74*cos(phase*.5)+.24*f["voice"]-.25*f["air"]
            color=(max(0.,hue),max(0.,-hue),1.)
            level=.33+.19*f["voice"]+.13*base+.09*wave+.07*f["weight"]
            if f.get("smooth_intro"):
                # Fixed RGB budget between instrument entries. The hue travels
                # through blue without a grey or black intermediate frame.
                phase=3.7*x-f.get("palette_phase",0.)
                hue=.9*cos(phase)
                color=(max(0.,hue),max(0.,-hue),1.)
                level=.39+.19*ease((f["shift"])/.96)+.16*base
            if f["wide"]:
                if (x<.5)==bool(f["side"]):
                    level-=.54*f["accent"]
                else:
                    level+=.12*f["accent"]
            elif i%3==int(f["side"])+1:
                level+=(.32-.76*ease((f["weight"]-.65)/.3))*f["accent"]
            out.append(tint(color,level*f["fade"]))
        return out
