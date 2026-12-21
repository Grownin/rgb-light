"""Infer lighting sections from a feature map, without paths, tags or track cues."""
from bisect import bisect_right
from itertools import groupby
from math import cos, pi
from statistics import mean

from pilot_kicks import percentile
from pilot_texture import Texture
from pilot_passages import attacks, boundary, tint


def smooth(x):
    x = max(0.,min(1.,x))
    return x*x*(3-2*x)


def segments(data):
    """Summarize half-second windows, then refine the edges at frame resolution."""
    frames = data["frames"]
    detail = data["details"]
    blocks = []
    for i in range(0,len(frames),25):
        part = frames[i:i+25]
        blocks.append([mean(row[k] for row in part) for k in (0,4,5,7)] +
                      [max(row[0] for row in detail[i:i+25])])
    if len(blocks)<12 or max(x[0] for x in blocks)<8:
        return []
    scales = [max(floor,percentile(col,.86)) for col,floor in
              zip(zip(*blocks),(12,36,50,35,40))]
    normalized = [[min(1.25,v/ref) for v,ref in zip(row,scales)] for row in blocks]
    labels = []
    for i,x in enumerate(normalized):
        window = normalized[max(0,i-2):i+3]
        energy,sub,bass,high,attack = map(mean,zip(*window))
        if x[0]<.08:
            label = "quiet"
        elif x[1]<.44 and x[4]<.32 and (x[0]<.86 or x[2]<.68):
            label = "break"
        elif energy>=.91 and high>=.86 and energy+high>=1.9 and sub>.61 and attack>.46:
            label = "peak"
        elif energy<.66 and high<.58:
            label = "hush"
        elif sub<.68 and energy<.85:
            label = "middle"
        else:
            label = "verse"
        labels.append(label)
    # Brief notches in a sustained chorus are not new sections.
    for _ in range(2):
        for i in range(1,len(labels)-1):
            if labels[i-1]==labels[i+1]:
                labels[i]=labels[i-1]
    def runs():
        pos = 0
        for kind,items in groupby(labels):
            end = pos+len(list(items))
            yield pos,end,kind
            pos=end
    for a,b,kind in list(runs()):
        minimum = 3 if kind in ("quiet","break") else 7
        if b-a<minimum and a and b<len(labels):
            labels[a:b]=[labels[a-1]]*(b-a)
    spans = []
    for a,b,kind in runs():
        tick = a*50
        if kind=="break" and b-a>=16 and all(k=="quiet" for _,k in spans):
            # No preceding bass to cut. Let the opening notes travel across the strip.
            kind="intro"
        elif not spans and kind=="break":
            kind = "hush"
        if spans and kind=="break" and any(k=="intro" for _,k in spans) and mean(x[2] for x in normalized[a:b])>.69:
            kind="middle"
        if spans and kind=="break":
            tick = boundary(frames,a/2,-1)
        elif spans and spans[-1][1]=="break":
            tick = boundary(frames,a/2,1)
            if kind=="verse" and b-a>=6:
                kind="rise"
        # Never snap a boundary past an adjacent short section.
        if spans:
            tick=max(spans[-1][0]+40,min(tick,b*50-50))
        if not spans or kind!=spans[-1][1]:
            spans.append((tick,kind))
    # A sustained increase just below the peak threshold can mark the
    # transition into a chorus. Keep the actual peak and its timing intact.
    result=[]
    for j,(t,kind) in enumerate(spans):
        result.append((t,kind))
        if kind!="verse" or j+1==len(spans) or spans[j+1][1]!="peak":
            continue
        stop=spans[j+1][0]//50
        start=stop
        for i in range(stop-1,t//50,-1):
            energy,sub,_,high,attack=map(mean,zip(*normalized[max(0,i-2):i+3]))
            if energy+high<1.79 or sub<.65 or attack<.46:
                break
            start=i
        if stop-start>=7 and start*50-t>=200:
            result.append((start*50,"surge"))
    return result


NAMES = {"intro":"Вступление","surge":"Подъём","peak":"Кульминация","break":"Обрыв баса","hush":"Тихая часть",
         "middle":"Вариация","rise":"Возвращение","quiet":"Тишина","verse":"Основной мотив"}


class Arrangement:
    def __init__(self,data):
        self.spans=segments(data)
        self.starts=[t for t,_ in self.spans]
        self.end=len(data["frames"])*2
        self.drums=attacks(data["details"],0,self.end,(0,.78,40))
        self.notes=attacks(data["details"],0,self.end,(2,.78,68))
        self.low=percentile([r[4] for r in data["frames"]],.85) if self.spans else 0.
        self.frames=data["frames"]
        self.texture=Texture(data) if any(k=="intro" for _,k in self.spans) else None

    def at(self,t):
        i=bisect_right(self.starts,t)-1
        start,kind=self.spans[i]
        end=self.starts[i+1] if i+1<len(self.starts) else self.end
        return kind,t-start,end-t

    def events(self,source):
        if not self.spans:
            return source
        result=[e for e in source if self.at(e[0])[0] not in ("intro","break","quiet") or e[2]>=100]
        # Only fill holes in dense passages, using observed low-frequency attacks.
        for t,q in self.drums:
            if q<.63 or self.at(t)[0] not in ("peak","rise"):
                continue
            if max(r[4] for r in self.frames[t//2:t//2+5])<max(38,.65*self.low):
                continue
            if all(abs(t-old)>=40 for old,_,_ in result):
                result.append((t,round(156+89*q),0))
        return sorted(result,key=lambda x:x[0])

    def apply(self,t,f):
        if not self.spans:
            return
        kind,age,left=self.at(t)
        idx=bisect_right(self.notes,(t,2.))
        tick,q=self.notes[idx-1] if idx else (-100,0.)
        f["pilot_status"]+=" · "+NAMES[kind]
        f.update(arrangement=NAMES[kind],part=kind,part_age=age/100,part_left=left/100,
                 note_level=q*(1-smooth((t-tick-10)/56)))
        if self.texture and kind not in ("quiet","break"):
            self.texture.apply(t,f)
        if kind in ("peak","rise"):
            f["pilot_style"]="strong"

    @staticmethod
    def paint(frame,f):
        kind=f.get("part")
        if not kind:
            return frame
        if f.get("texture"):
            return Texture.paint(frame,f)
        age=f["part_age"]
        note=f["note_level"]
        beat=1-smooth((f["kick_age"]-10)/(17-3*f.get("genre_drums",1.)))
        result=[]
        for i,pixel in enumerate(frame):
            x=i/(len(frame)-1)
            if kind=="peak":
                # A dark valley makes a single strong attack visible even at 2%.
                color=(1.,0.,.08+.55*x)
                level=.17+.83*beat
            elif kind=="surge":
                color=(.66+.34*x,0.,1.-.52*x)
                level=.23+(.75 if i%4 else .45)*beat
            elif kind=="intro":
                wave=.5+.5*cos(6.28*x-age*.84)
                color=(.17+.46*wave,.28*(1-wave),1.)
                level=smooth(age/1.4)*(.24+.16*wave+.36*note*wave)
            elif kind=="break":
                color=(0.,.35+.5*x,1.)
                level=smooth((age-.55)/1.7)*(.26+.18*note) if i%2==0 else 0.
            elif kind=="quiet":
                color,level=(0.,.3,1.),.18
            elif kind=="hush":
                color=(0.,.32+.42*x,1.)
                level=(.27+.22*note+.20*beat) if i%2==0 else .12
            elif kind=="middle":
                # Two opposing waves reveal a different motif at a lower energy.
                wave=.5+.5*cos(6.28*abs(x-.5)-age*1.35)
                color=(.21+.65*wave,0.,1.)
                level=.24+.22*wave+.30*note*wave+.24*beat
            elif kind=="rise":
                ramp=smooth((age-.65*x)/3.6)
                color=(.28+.72*ramp,0.,1.-.72*ramp)
                level=.20+.24*ramp+(.28+.28*ramp)*beat
            else:
                color=pixel
                level=.42+.58*smooth((max(pixel)-.58)/.42)
            result.append(tint(color,level))
        return result
