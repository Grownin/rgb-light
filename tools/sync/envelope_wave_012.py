"""Read-only 6s envelope derivation and local, budget-preserving bass wave."""
from dataclasses import dataclass
from math import sin, pi
from statistics import median

from primary_analysis import HOP, RATE, LEVEL_COLUMNS
from verified_body_0216 import checkpoint,checkpoint_every
from primary_cues_012 import PrimaryCueView, _rows, _number

ARRIVAL=.70
MAX_STEPS=3
OBSERVED_COOL=frozenset()  # No hardware-specific pair shipped.
CALM_SECTIONS=frozenset(("intro","outro","quiet","bridge","break","verse","inst"))


@dataclass(frozen=True,slots=True)
class QuietFade:
    first: float
    evidence: float
    bottom: float
    last: float
    reference_db: float
    bottom_db: float

    def scale_at(self,position):
        progress=max(0.,min(1.,(position-self.first)/max(1.,self.bottom-self.first)))
        return round((1-progress)*2)/2


@dataclass(frozen=True,slots=True)
class BassPulse:
    onset: float
    start: float
    end: float
    cycle_s: float
    chain_proof: float

    def phase(self,position):
        return max(0.,min(1.,(position-self.start)/max(.2,self.end-self.start)))


@dataclass(frozen=True,slots=True)
class EnvelopePlan:
    track: str
    uid: str
    fades: tuple
    pulses: tuple
    calm: tuple=()
    duration_s: float=1200.

    def calm_at(self,position):
        return _number(position,0,self.duration_s) and any(a<=position<b for a,b in self.calm)

    def at(self,position):
        if not _number(position,0,self.duration_s):return None,None
        return (next((e for e in self.fades if e.first<=position<e.last),None),
                next((e for e in self.pulses if e.start<=position<e.end),None))


def _middle(rows,first,last,col=0):
    start=max(0,round(first*25));end=max(start,round(last*25))
    seq=[r[col] for r in rows[start:end] if r[col] is not None]
    return median(seq) if seq else -96.


def fade_windows(mix,bass,limit=20):
    """Find a multi-second downward envelope before a stable low-energy trough.

    Already-prepared, exact-track evidence may cover the decline preceding
    confirmation; no online signal or predictions. Never treat an instant
    cut, an ordinary quiet intro, or the subsequent recovery as a fade.
    """
    whole=min(len(mix),len(bass))//25
    m=[_middle(mix,i,i+1) for i in range(whole)]
    b=[_middle(bass,i,i+1) for i in range(whole)]
    kept=[]
    for t in range(10,whole-5):
        checkpoint_every(t)
        if kept and t<kept[-1].last+5:continue
        early=median(m[t-9:t-5]);middle=median(m[t-5:t-2])
        floor=median(m[t:t+3]);low_bass=median(b[t:t+3])
        if not (-53<=floor<=-31 and early>=-34 and early-floor>=10
                and early-middle>=2.8 and middle-floor>=3.5
                and median(b[t-9:t-5])-low_bass>=11 and low_bass<=-40):
            continue
        if max(m[t:t+4])>floor+5.0:continue
        if any(m[i]-m[i+1]>10. for i in range(t-4,t+1)):continue
        last=min(whole,t+18)
        for i in range(t+4,last-1):
            if min(m[i:i+2])>=max(-31.,floor+5.):
                last=i-.65;break
        if last-t<4:continue
        begin=t-5.
        bottom=min(last-1.,t+4.)
        if bottom-begin<5:continue
        kept.append(QuietFade(begin,t+2.,bottom,last,round(early,2),round(floor,2)))
        if len(kept)>=limit:break
    return tuple(kept)


def bass_pulses(rows,attack_samples,seconds,max_attacks=20000,max_events=180):
    """Repeated sustained separated-bass onsets, not main-beat substitutions."""
    attacks=[]
    if type(attack_samples) is not list or len(attack_samples)>max_attacks:return ()
    for s in attack_samples:
        checkpoint()
        if type(s) is not int or not 0<s<=seconds*RATE+1:continue
        t=s/RATE
        if t<.45 or t+1.2>=seconds or attacks and t-attacks[-1]<.55:continue
        attacks.append(t)
    strong=[]
    for t in attacks:
        low=_middle(rows,t-.53,t-.08)
        peak=_middle(rows,t+.30,t+.97)
        if (not -49.<=peak<=3. or peak-low<4.0
                or _middle(rows,t+.36,t+1.08,1)<-21.
                or _middle(rows,t+.75,t+1.12)<peak-6.):
            continue
        if strong and t-strong[-1]<1.0:continue
        strong.append(t)
    phrases={}
    for i,(a,b,c) in enumerate(zip(strong,strong[1:],strong[2:])):
        x,y=b-a,c-b
        if not (2.2<=x<=6.2 and 2.2<=y<=6.2 and abs(x-y)<=max(.50,.20*min(x,y))):continue
        for t in (a,b,c):
            if t not in phrases:phrases[t]=((x+y)/2,c+.30)
    events=[]
    for i,t in enumerate(sorted(phrases)):
        cycle,proof=phrases[t]
        peak=_middle(rows,t+.30,t+.97)
        end=min(seconds,t+min(cycle-.20,3.55))
        for s in range(17,round((end-t)*25),5):
            at=t+s/25
            if (_middle(rows,at-.16,at+.06)<peak-16. and
                    _middle(rows,at-.12,at+.12,1)<-20.):
                end=at;break
        if end-t<1.05:continue
        events.append(BassPulse(round(t,4),round(t+.18,4),round(end,4),round(cycle,3),round(proof,4)))
        if len(events)>=max_events:break
    return tuple(events)


def calm_windows(mix):
    """Quiet-like in dynamics, not necessarily in notes/arrangement."""
    sec=len(mix)//25
    med=[_middle(mix,i,i+1) for i in range(sec)]
    flags=[False]*sec
    for t in range(4,sec):
        checkpoint_every(t)
        prev=med[t-4:t+1]
        flags[t]=(-47<=median(prev)<=-15.5 and max(prev)-min(prev)<=4.2
                  and max(abs(a-b) for a,b in zip(prev,prev[1:]))<=3.)
    out=[];start=None
    for i,active in enumerate([*flags,False]):
        if active and start is None:start=i
        elif not active and start is not None:
            if i-start>=3:out.append((start+0.,i-.3))
            start=None
    return tuple(out)


def hold_hue(features,current,previous,held_s):
    """Coalesce an unprotected immediate hue rebound, never an intensity change."""
    from send_policy import protected
    if (features.get("ai_section") not in CALM_SECTIONS or protected(features)
            or not _number(features.get("kick_age"),65,120000)
            or not _number(features.get("next_kick"),85,120000)
            or not _number(held_s,0.,.34)):
        return False
    a,b=_channels(current),_channels(previous)
    return a is not None and b is not None and a!=b and 0<sum(a)<=7 and sorted(a)==sorted(b)


def plan_from_body(track,uid,body,*,long_duration=None):
    n=body["timebase"]["frames"]
    mix=_rows(body["sources"]["mix"]["dynamics"],n,LEVEL_COLUMNS,HOP,"rms_dbfs")
    bass=_rows(body["sources"]["bass"]["dynamics"],n,LEVEL_COLUMNS,HOP,"rms_dbfs","relative_mix_db")
    if long_duration is None:
        return EnvelopePlan(track,uid,fade_windows(mix,bass),
              bass_pulses(bass,body["sources"]["bass"]["amplitude_attacks_samples"],n/RATE),calm_windows(mix))
    seconds=n/RATE
    if not 1200<seconds<=5100 or seconds!=long_duration:raise ValueError("unapproved long envelope duration")
    return EnvelopePlan(track,uid,fade_windows(mix,bass,max(20,int(seconds/5)+1)),
              bass_pulses(bass,body["sources"]["bass"]["amplitude_attacks_samples"],seconds,max(20000,int(seconds*25/4)+2),max(180,int(seconds)+2)),
              calm_windows(mix),seconds)


class EnvelopeView(PrimaryCueView):
    """Same pinned 6s validation; build additional envelope hints only."""
    def __init__(self,*args,**kw):
        super().__init__(*args,share_role="envelope",plan_builder=plan_from_body,plan_has=lambda p:bool(p.fades or p.pulses or p.calm),**kw)


def eligible_quiet(features,position,age,fade):
    """Only replace the native wave at an already confirmed quiet transition."""
    from send_policy import SPECIAL
    if (type(fade) is not QuietFade or features.get("mapped") is not True
            or features.get("ai_section") not in CALM_SECTIONS
            or not _number(position,fade.first,fade.last) or not _number(age,0.,.18)
            or not _number(features.get("kick_age"),85,120000)
            or not _number(features.get("next_kick"),100+age*100,120000)
            or not _number(features.get("ai_left"),.8+age,1200)
            or any(features.get(k) for k in ("impact","drum","lit","whole","ai_strong","hold","reserve_bass","ai_crest","ai_cut"))
            or any(k in features for k in SPECIAL if k!="native_gradient")):
        return False
    return bool(features.get("native_gradient"))


def fade_color(original,scale):
    """Stay with the author-rendered hue; drop light, never to black."""
    try:rgb=tuple(bytes.fromhex(original.removeprefix("#")))
    except (AttributeError,ValueError):return None
    if len(rgb)!=3 or not 1<=sum(rgb)<=7 or not _number(scale,0.,1.):return None
    units=max(1,round(sum(rgb)*(.30+.70*scale)))
    weights=[v/sum(rgb)*units for v in rgb]
    vals=list(map(int,weights))
    for i in sorted(range(3),key=lambda i:vals[i]-weights[i])[:units-sum(vals)]:vals[i]+=1
    return "#"+bytes(vals).hex()


@dataclass(frozen=True,slots=True)
class BassPatch:
    pixels: tuple
    stage: int
    offset: int
    boundary: int
    tones: tuple
    palette: str


def _channels(c):
    if type(c) is not str or len(c)!=7 or c[0]!="#":return None
    try:return tuple(bytes.fromhex(c[1:]))
    except ValueError:return None


def bass_patch(payload,features,pulse,position,age,room):
    """Shift one already-present blue/green boundary in an old, approved packet.

    Meant to run AFTER send-policy and adaptive bulk checks; no route, delay
    or new optical colors/runs. Do not use a fill calibration as a bulk pair.
    """
    from itertools import groupby
    from send_policy import protected
    if (type(pulse) is not BassPulse or not _number(position,pulse.start,pulse.end-.08)
            or not _number(age,0.,.18) or protected(features)
            or any(features.get(k) for k in ("weak_mix_texture","ai_downbeat"))
            or type(payload) not in (tuple,list) or len(payload)!=200
            or type(room) not in (tuple,list) or len(room)!=3
            or any(type(v) is not int for v in room) or not 0<room[0]<room[1]<room[2]==200):
        return None
    role=features.get("instrument_layers",{}).get("bass",{})
    if type(role) is not dict or role.get("active") is not True or not _number(role.get("body"),.18,1.):
        return None
    phase=pulse.phase(position)
    stage=min(2,int(phase*3))
    amplitude=max(4,round(13*sin(pi*phase)))
    centre=room[0]+(room[1]-room[0])*(.08+.84*phase)
    spans=[];at=0
    for c,g in groupby(payload):
        n=sum(1 for _ in g);rgb=_channels(c)
        if rgb is None:return None
        spans.append((at,at+n,c,rgb));at+=n
    if not 2<=len(spans)<=14:return None
    candidates=[]
    for ((lo,cut,left,x),(_,hi,right,y)) in zip(spans,spans[1:]):
        if (not room[0]<=cut<=room[1] or not 0<sum(x)<=7 or sorted(x)!=sorted(y)
                or x[0]!=y[0] or (x[1],x[2])!=(y[2],y[1]) or x[1]==x[2]):
            continue
        # Keep viewer-tested known contrast first. Otherwise use only a pair
        # already selected in this exact output, never a synthesized tint.
        verified=frozenset((left,right))==OBSERVED_COOL
        sign=1 if x[2]>=x[1] else -1
        if stage==2:sign=-sign
        stop=min(hi-4,room[1],cut+amplitude) if sign==1 else max(lo+4,room[0],cut-amplitude)
        if not 4<=abs(stop-cut)<=13:continue
        candidates.append((not verified,abs(cut-centre),cut,stop,left,right))
    if not candidates:return None
    unverified,_,cut,stop,left,right=min(candidates)
    x,y=sorted((cut,stop));fill=left if stop>cut else right
    output=tuple(payload[:x])+(fill,)*(y-x)+tuple(payload[y:])
    return BassPatch(output,stage,stop-cut,cut,(left,right),
                    "observed-cool-pair" if not unverified else "already-present-not-calibrated")
