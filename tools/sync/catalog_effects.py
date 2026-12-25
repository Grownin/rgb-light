"""Opt-in catalogue of colour-only treatments for pre-existing, approved spatial C frames.

No timing loop, I/O, recorded audio, model inference, new beat, LED geometry or power control.
C downbeats are estimated boundaries; four bins are a visual summary, not a time-signature claim.
"""
from bisect import bisect_left, bisect_right
from collections import Counter
from itertools import groupby
from math import isfinite
from statistics import median

from original_composition import _instrument_protected

MODES = {
    "off":"Выкл.", "auto":"Авто · по музыкальным подсказкам", "riff":"Отпечаток риффа · басовый рисунок", "bar":"След предыдущего такта",
    "wall":"Стена и трещины", "duet":"Два независимых голоса", "memory":"Память тембра",
    "scale":"Смена масштаба", "lock":"Ритмический замок", "hinge":"Гармонический шарнир · хрома микса",
    "reply":"Вопрос–ответ · голос и фон", "strata":"Археология слоёв",
}
ROLES=("voice","bass","drums","other")
OBSERVED=("#010102","#010201")
MAX_TICKS=2160000 # up to six hours; avoid building an unbounded array on corrupt data
LEDS=200


def _unit(x):
    return type(x) in (float,int) and isfinite(x) and 0<=x<=1

def _mean(seq):
    return sum(seq)/len(seq) if seq else None

def _history(seq,a,b):
    return seq[bisect_left(seq,a):bisect_left(seq,b)]

def _spectrum(rows,i,col):
    if not 0<=i<len(rows) or not isinstance(rows[i],(list,tuple)) or len(rows[i])<=col:return None
    v=rows[i][col]
    return v if _unit(v) else None

def _role_levels(layers,i):
    levels=getattr(layers,"levels",())
    active=getattr(layers,"blocks",())
    if not 0<=i<min(len(levels),len(active)):return None,None
    l,b=levels[i],active[i]
    if len(l)!=4 or len(b)!=4 or not all(_unit(x) for x in l) or not all(type(x) is bool for x in b):
        return None,None
    return l,b


class CatalogPlan:
    """Construct once per validated C score. at() is deterministic, seek-safe and side-effect free."""
    def __init__(self,score=None,stems=None,layers=None):
        self.end=0;self._rows=();self._down=();self._bars=();self._starts=();self._ends=()
        m=getattr(score,"m",None)
        if not isinstance(m,dict):return
        seg=m.get("segments",())
        if (not isinstance(seg,(list,tuple)) or not seg or
            not all(isinstance(s,(list,tuple)) and len(s)==3 and type(s[0]) is int and type(s[1]) is int
                    and 0<=s[0]<=s[1]<=MAX_TICKS and type(s[2]) is str for s in seg)
            or any(a[1]>b[0] for a,b in zip(seg,seg[1:]))):return
        end=seg[-1][1]
        if end<=0:return
        down=getattr(score,"downbeats",())
        if not isinstance(down,(list,tuple)) or not all(type(t) is int for t in down):down=()
        down=tuple(t for t in down if 0<=t<=end)
        if any(a>=b for a,b in zip(down,down[1:])):down=()
        kicks=tuple(sorted({r[0] for r in getattr(score,"kicks",())
                           if isinstance(r,(list,tuple)) and len(r)>=2 and type(r[0]) is int
                           and 0<=r[0]<=end and type(r[1]) in (int,float) and r[1]>=200}))
        # Each completed downbeat interval has independent kit and bass-attack signatures.
        # Do not use the current incomplete bar as its predecessor or silently synthesize missing beats.
        hist=[];bars=[];prev_mask=None
        for a,b in zip(down,down[1:]):
            width=b-a
            if not 80<=width<=1100:
                hist.clear();bars.append((None,None));prev_mask=None;continue
            ticks=_history(kicks,a,b)
            mask=0
            for t in ticks:mask |= 1<<min(3,(t-a)*4//width)
            signature=None
            if stems and (b+1)//2<=len(stems):
                q=[]
                for k in range(4):
                    begin,stop=(a+width*k//4+1)//2,(a+width*(k+1)//4+1)//2
                    chunk=stems[begin:stop]
                    if not chunk or any(len(r)<5 or type(r[4]) is not int or not 0<=r[4]<=255 for r in chunk):break
                    q.append(sum(r[4] for r in chunk)/len(chunk)/255)
                if len(q)==4 and max(q)>=.06 and max(q)-min(q)>=.045:
                    edge=min(q)+.55*(max(q)-min(q))
                    signature=sum(1<<i for i,v in enumerate(q) if v>=edge)
            repeated=signature is not None and any(s==signature and .75<=width/w<=1.25 for s,w in hist[-8:])
            bars.append((prev_mask,signature if repeated else None))
            hist.append((signature,width))
            prev_mask=mask if mask else None

        starts=[s[0] for s in seg];spectrum=getattr(layers,"spectrum",())
        # Previous-part colour memory uses existing smoothed whole-mix warmth, not guessed instruments.
        section_warm=[]
        for a,b,_ in seg:
            vals=[_spectrum(spectrum,i,0) for i in range((a+99)//100,min(len(spectrum),b//100))]
            val=[x for x in vals if x is not None]
            section_warm.append(_mean(val) if len(val)>=2 else None)
        entries={r:[] for r in ROLES}
        for cue in getattr(layers,"cues",()):
            if getattr(cue,"kind",None)=="entry" and getattr(cue,"role",None) in entries and type(cue.tick) is int:
                entries[cue.role].append(cue.tick)
        for e in entries.values():e.sort()
        rows=[]
        for t in range(0,end,50):
            i=t//50;si=bisect_right(starts,t)-1;d={}
            if si<0 or t>=seg[si][1]:
                rows.append(d);continue
            sec_start,sec_end,_=seg[si]
            l,b=_role_levels(layers,i)
            if l is not None:
                prev= [_role_levels(layers,j)[0] for j in range(max(0,i-2),i+1)]
                if len(prev)==3 and all(v is not None for v in prev) and all(v[3]>=.43 for v in prev) and b[3] and (b[1] or b[2]):
                    d["wall"]=1 if (_mean([v[2] for v in prev[:-1]]) or 0)-l[2]>=.12 else 0
                if b[0] and b[1] and min(l[0],l[1])>=.20:
                    d["duet"]=1 if l[0]>=l[1] else 0
                counts=[]
                for j in range(max(0,i-2),i+1):
                    ll,bb=_role_levels(layers,j)
                    if ll is not None: counts.append(sum(a and v>=.15 for a,v in zip(bb,ll)))
                if len(counts)==3 and min(counts)>=1 and max(counts)-min(counts)<=1:
                    d["scale"]=int(median(counts))
                # Switch between dominant separated voice and residual backing. This is not guitar recognition.
                def dominant(j):
                    a,h=_role_levels(layers,j)
                    if a is None:return None
                    if h[0] and a[0]>=.22 and a[0]-a[3]>=.12:return 0
                    if h[3] and a[3]>=.22 and a[3]-a[0]>=.12:return 1
                    return None
                now=[dominant(j) for j in range(i-2,i+1)] if i>=2 else []
                past=[dominant(j) for j in range(i-8,i-3)] if i>=8 and (i-8)*50>=sec_start else []
                if now and now[0] is not None and len(set(now))==1 and past.count(1-now[0])>=3:
                    d["reply"]=now[0]
                active=[]
                for k,role in enumerate(ROLES):
                    j=bisect_right(entries[role],t)-1
                    if b[k] and l[k]>=.12 and j>=0:active.append((entries[role][j],k))
                if len(active)>=2 and len({a for a,_ in active})>=2:
                    d["strata"]=tuple(k for _,k in sorted(active))
            if si>0 and seg[si-1][2]!=seg[si][2] and 100<=t-sec_start<1000:
                a,z=section_warm[si-1],section_warm[si]
                if a is not None and z is not None and abs(a-z)>=.08:d["memory"]=int(z>a)
            # Confidence-filtered pitch-class distribution changes; no chord identity or harmonic causality.
            h=_spectrum(spectrum,t//100,3)
            if h is not None and h>=.20:d["hinge"]=1 if h>=.34 else 0
            n=bisect_right(kicks,t)
            if n>=5:
                ev=kicks[n-5:n];spans=[v-u for u,v in zip(ev,ev[1:])];mid=median(spans)
                if 28<=mid<=150 and all(abs(x-mid)<=.18*mid for x in spans) and t-ev[-1]<=1.3*mid:
                    # Stable fingerprint keyed to period, not a changing phase on every tick.
                    d["lock"]=int(mid//12)%4
            rows.append(d)
        self.end=end;self._rows=tuple(rows);self._down=down;self._bars=tuple(bars)
        self._starts=tuple(starts);self._ends=tuple(s[1] for s in seg)

    def at(self,t):
        if type(t) is not int or not 0<=t<self.end:return {}
        si=bisect_right(self._starts,t)-1
        if si<0 or t>=self._ends[si]:return {}
        # Never carry a half-second aggregate across an annotated part/gap boundary.
        d=dict(self._rows[t//50]) if t//50*50>=self._starts[si] else {}
        j=bisect_right(self._down,t)-1
        if 0<=j<len(self._bars):
            bar,riff=self._bars[j]
            if bar is not None:d["bar"]=bar
            if riff is not None:d["riff"]=riff
        # Select once per four-second segment-local window from its first
        # half-second aggregate. At a missing cue, leave the original frame.
        block=self._starts[si]+((t-self._starts[si])//400)*400
        reference=((block+49)//50)*50
        if reference<self._ends[si] and reference//50<len(self._rows):
            candidates=dict(self._rows[reference//50])
            bj=bisect_right(self._down,reference)-1
            if 0<=bj<len(self._bars):
                bar,riff=self._bars[bj]
                if bar is not None:candidates["bar"]=bar
                if riff is not None:candidates["riff"]=riff
            priority=("strata","reply","hinge","duet","riff","bar","wall","memory","scale","lock")
            available=[k for k in priority if k in candidates]
            if available:
                chosen=available[(block//400)%len(available)]
                if chosen in d:d["auto"]=chosen
        return d


def _ink(mode,v,x):
    """Map centre along an EXISTING run to one of two in-frame hues, or leave it alone."""
    if mode in ("riff","bar"):
        if type(v) is not int or not 1<=v<=15:return None
        if mode=="bar":
            # Four chronological bins across the strip; shade the middle of populated bins.
            q=min(3,int(x*4))
            return q%2 if v&(1<<q) and .18<=(x*4)%1<=.82 else None
        # Recurrent bass fingerprint reflected around the centre, unlike the left-to-right bar.
        z=min(3,int(abs(x-.5)*8))
        return int(x>=.5) if v&(1<<z) else None
    if mode=="strata":
        if (not isinstance(v,(tuple,list)) or not 2<=len(v)<=4
                or any(type(i) is not int or not 0<=i<=3 for i in v) or len(set(v))!=len(v)):return None
        for order,role in enumerate(v):
            if abs(x-(role+.5)/4)<(.045+.012*order):return order%2
        return None
    if type(v) is not int:return None
    if mode=="scale" and 1<=v<=4:
        # A dense sustained mix: broad regions. Sparse stems: spaced shorter islands.
        width=2 if v>=3 else 6
        return int(x>=.5) if .22<=(x*width)%1<=.67 else None
    if mode=="lock" and 0<=v<=3:
        k=int(x*8)
        return (k//2)%2 if (k-v)%4<2 else None
    if v not in (0,1):return None
    if mode=="wall":
        if .12<=x<=.33 or .72<=x<=.89:return 0
        return 1 if v and .45<=x<=.54 else None
    if mode=="duet":
        if .08<=x<=.18+.10*(1-v):return 0
        return 1 if .60<=x<=.74+.10*v else None
    if mode=="memory":
        if x<.28:return 1-v
        return v if x>=.75 else None
    if mode=="hinge":
        pivot=.39 if not v else .62
        if pivot-.15<=x<pivot:return 0
        return 1 if pivot<=x<pivot+.15 else None
    if mode=="reply":
        centre=.28 if v==0 else .72
        return v if abs(x-centre)<=.19 else None
    return None


def compose_catalog(pixels, features, mode, *, spatial_approved=False, protected=True):
    """Return (original,None) when unsupported or imperceptible digitally. Never request a send.

    Only recolour whole runs. Pick existing nonblack colours with the exact same per-pixel
    sum and maximum, preferring the reported cool pair if both are already present.
    Neither contrast nor perceptual brightness on the physical strip has been measured here.
    """
    p=tuple(pixels) if isinstance(pixels,(tuple,list)) else ()
    if mode=="auto":
        cue=features.get("catalog_cue") if isinstance(features,dict) else None
        selected=cue.get("auto") if isinstance(cue,dict) else None
        if type(selected) is not str or selected not in MODES or selected in ("off","auto"):
            return p,None
        mode=selected
    if (type(mode) is not str or mode not in MODES or mode=="off" or len(p)!=LEDS or
        spatial_approved is not True or protected is not False or not isinstance(features,dict)
        or not isinstance(features.get("catalog_cue"),dict) or mode not in features["catalog_cue"]
        or _instrument_protected(features) or features.get("ai_crest") or features.get("percussion")
        or features.get("weak_percussion") or features.get("weak_mix_texture")):return p,None
    if any(not isinstance(c,str) or len(c)!=7 or c[0]!="#" or any(v not in "0123456789abcdef" for v in c[1:]) for c in p):return p,None
    counts=Counter(p)
    groups={}
    for c in counts:
        if c!="#000000":
            v=bytes.fromhex(c[1:])
            groups.setdefault((sum(v),max(v)),[]).append(c)
    pairs={}
    for colors in groups.values():
        if len(colors)<2:continue
        # A calibrated pair first, otherwise two most-used existing hues of this exact budget.
        # No pure red/white guesses. A one-colour/black frame cannot become a new palette.
        q=OBSERVED if all(c in colors for c in OBSERVED) else tuple(sorted(colors,key=lambda k:(-counts[k],k))[:2])
        for c in q:pairs[c]=q
    if not pairs:return p,None
    dest=[];start=0;modified=0
    for c,g in groupby(p):
        n=sum(1 for _ in g);selected=_ink(mode,features["catalog_cue"][mode],(start+n*.5)/LEDS)
        target=c if selected is None or c not in pairs or modified+n>LEDS//2 else pairs[c][selected]
        if target!=c:modified+=n
        dest.extend([target]*n);start+=n
    if not modified or len(set(dest)-{"#000000"})<2:return p,None
    return tuple(dest),mode
