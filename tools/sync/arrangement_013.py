"""Derive bounded arrangement cues from a verified prepared 6s sidecar.

No decoding, stem separation, genre recognition, confidence claims, or output
transactions. The name/UID are identity only; all inference below uses envelopes.
"""
from bisect import bisect_left
from dataclasses import dataclass
from math import isfinite, sin, pi, ceil
from statistics import median

from primary_analysis import HOP, RATE, LEVEL_COLUMNS
from verified_body_0216 import checkpoint,checkpoint_every
from primary_cues_012 import PrimaryCueView, _rows

ROLES=("mix","vocals","bass","drums","guitar","piano","other")
BACKING=tuple(range(2,len(ROLES)))
BIN_S=.20
MAX_CUTS=48
MAX_TEXTURES=32
MAX_GROOVES=48


@dataclass(frozen=True,slots=True)
class Cue:
    kind: str
    start: float
    end: float
    evidence: float
    changes: tuple
    remains: tuple=()
    quiet_context: bool=False

    def public(self):
        return dict(kind=self.kind,start_s=self.start,end_s=self.end,
                    evidence_s=self.evidence,changes=self.changes,remains=self.remains)


@dataclass(frozen=True,slots=True)
class Arrangement:
    track: str
    uid: str
    cuts: tuple=()
    texture: tuple=()
    grooves: tuple=()

    @property
    def events(self):return (*self.cuts,*self.texture,*self.grooves)

    def at(self,position,*,slot=False):
        if type(position) not in (int,float) or not isfinite(position):return None
        # A short gap is more specific than a new long texture, and both
        # take precedence over a broad bass bed.
        return next((x for seq in (self.cuts,self.texture,self.grooves) for x in seq
                     if x.start-(_lead(x) if slot else 0.)<=position<x.end),None)


def _lead(cue):
    # Prepared exact clock: up to four 40-ms frames only for an existing
    # packet in flight. This is transport anticipation, not an earlier
    # music annotation, and never applies to kick/return scheduling.
    return .16 if cue.kind in ("layer-gap","texture") else 0.


def _db(v):
    return v if type(v) in (int,float) and isfinite(v) else -98.


def _atomic_rows(body):
    n=body["timebase"]["frames"]
    tables=[_rows(body["sources"][role]["dynamics"],n,LEVEL_COLUMNS,HOP,"rms_dbfs") for role in ROLES]
    return tuple(tuple(_db(x[0]) for x in row) for row in zip(*tables))


def _dense(body,raw=None):
    raw=_atomic_rows(body) if raw is None else raw
    return tuple(_median(raw[i:i+5]) for i in range(0,len(raw),5))


def _refine_gap(raw,when,look_back,look_after):
    # Require four consecutive 40-ms original rows, not a guessed lead.
    if not raw:return when
    first=max(0,round((when-look_back)*25))
    last=min(len(raw)-4,round((when+look_after)*25))
    for i in range(first,last+1):
        if all(_voice_only(r) for r in raw[i:i+4]):
            return round(i*.04,3)
    return when


def _voice_only(row):
    return (-40<=row[0] and row[1]>=row[0]-5.
            and all(row[k]<=max(-55.,row[0]-37.) for k in BACKING))


def _quiet_backing(row):
    return all(row[k]<=max(-55.,row[0]-37.) for k in BACKING)


def _listed(row,k):
    return row[k]>=max(-57.,row[0]-25.)


def _median(rows):
    return tuple(median(r[i] for r in rows) for i in range(len(ROLES)))


def _prevalent(rows,i,at_least=2):
    return sum(_listed(r,i) for r in rows)>=at_least


def dropouts(rows,raw=None,limit=MAX_CUTS):
    """An exposed voice after coordinated, reversible removal of the backing.

    A brief low-voice break may bridge inside the same silent-backing interval;
    a held isolated note, ordinary onset, master silence, and a permanent
    section boundary are not short dropouts.
    """
    n=len(rows);i=0;result=[]
    while i<n:
        checkpoint_every(i)
        if not _voice_only(rows[i]):i+=1;continue
        begin=i;j=i+1;silence=0
        while j<n:
            if _voice_only(rows[j]):silence=0
            elif _quiet_backing(rows[j]) and silence<2:silence+=1
            else:break
            j+=1
        i=j
        last=j
        while last>begin and not _voice_only(rows[last-1]):last-=1
        length=last-begin
        if not (begin>=5 and last+5<n and 2<=length<=20
                and sum(_voice_only(r) for r in rows[begin:last])>=max(2,.62*length)):
            continue
        before=rows[max(0,begin-6):begin]
        after=rows[last:last+6]
        trough=_median(rows[begin:last])
        prev=_median(before);post=_median(after)
        common=tuple(ROLES[k] for k in BACKING if
               _prevalent(before,k) and _prevalent(after,k)
               and max(prev[k],max(x[k] for x in before)-6)-trough[k]>=16
               and max(post[k],max(x[k] for x in after)-6)-trough[k]>=16)
        if len(common)<2:continue
        # Return is evidenced after a brief stable rebuilding interval; do
        # not command the accent at the return kick itself.
        t0=_refine_gap(raw,round(begin*BIN_S,3),.20,.20)
        t1=round(last*BIN_S,3)
        result.append(Cue("layer-gap",t0,t1,round(t0+.16,3),common,("vocals",)))
        result.append(Cue("layer-return",round(t1+.28,3),round(t1+1.50,3),round(t1+.28,3),common,("vocals",)))
        if len(result)>=limit:break
    return tuple(result)


def multi_withdrawals(rows,previous=(),limit=MAX_CUTS):
    """Several previously strong layers go quiet while another keeps playing.

    Apply deliberately stricter persistence than the vocal-only exception:
    three 200-ms bins, majority of known active layers, a still audible
    survivor, and a verified return. Ordinary silent entrances and one-hit
    fills are not withdrawals.
    """
    out=[];i=7;n=len(rows)
    while i<n-9 and len(out)<limit:
        checkpoint_every(i)
        t=i*BIN_S
        if any(x.kind=="layer-gap" and x.start-.45<=t<x.end+.60 for x in previous):
            i+=1;continue
        lead=rows[i-6:i];old=_median(lead)
        # Activity in both halves rejects an isolated transient in the lead.
        active=tuple(k for k in range(1,len(ROLES)) if
              _prevalent(lead[:3],k,2) and _prevalent(lead[3:],k,2) and _listed(old,k))
        if len(active)<3:
            i+=1;continue
        def missing(r,k):
            return r[k]<=max(-53.,r[0]-34.) and old[k]-r[k]>=15.5
        def audible(r,k):
            return r[k]>=max(-43.,r[0]-14.) and r[0]>=max(-39.,old[0]-14.)
        probe=rows[i:i+3]
        muted=tuple(k for k in active if all(missing(r,k) for r in probe))
        save=tuple(k for k in active if k not in muted and sum(audible(r,k) for r in probe)>=2)
        if len(muted)<2 or len(muted)*2<=len(active) or not save:
            i+=1;continue
        def still(r):return all(missing(r,k) for k in muted) and any(audible(r,k) for k in save)
        end=i+3
        while end<n-6 and end-i<=21 and still(rows[end]):end+=1
        if end-i>20 or end+6>=n:
            i=end;continue
        after=rows[end:end+6]
        comeback=[k for k in muted if _prevalent(after,k,3)]
        if len(comeback)<2:
            i=end;continue
        first=round(i*BIN_S,3);last=round(end*BIN_S,3)
        changes=tuple(ROLES[k] for k in muted);survivors=tuple(ROLES[k] for k in save)
        if any(x.kind=="layer-gap" and first<x.end+.40 and last>x.start-.40 for x in previous):
            i=end;continue
        out.append(Cue("layer-gap",first,last,round(first+.60,3),changes,survivors))
        out.append(Cue("layer-return",round(last+.28,3),round(last+1.50,3),round(last+.28,3),changes,survivors))
        i=end+5
    return tuple(out)


def texture_changes(rows,cuts,limit=MAX_TEXTURES):
    """Full-recording relative layer reweighting, not a genre classifier."""
    result=[];proposals=[]
    for i in range(18,len(rows)-23,2):
        if i%256==18:checkpoint()
        if any(abs(i*BIN_S-c.start)<2.6 for c in cuts):continue
        lefts=(rows[i-15:i-10],rows[i-10:i-5])
        rights=(rows[i+4:i+9],rows[i+9:i+14],rows[i+14:i+19])
        pre=_median(rows[i-15:i-5]);post=_median(rows[i+4:i+19])
        if (min(pre[0],post[0]) < -34. or abs(pre[0]-post[0])>8.5):continue
        # A true change should persist across both lead averages. Differing
        # windows on either side are more likely a passing bass note or beat.
        def role_rel(x,k):return x[k]-x[0]
        signs=[]
        for k in range(1,len(ROLES)):
            l=[role_rel(_median(x),k) for x in lefts]
            r=[role_rel(_median(x),k) for x in rights]
            a,b=median(l),median(r)
            if ((min(l)>=-27. and max(r)<=min(l)-8.5 and (max(r)<=-25. or a-b>=15.))
                    or (min(r)>=-27. and max(l)<=min(r)-8.5 and (max(l)<=-25. or b-a>=15.))):
                signs.append((ROLES[k],"up" if b>a else "down",abs(a-b)))
        if len(signs)<2 or not any(w>=15 for _,_,w in signs):continue
        if not {"up","down"}.issubset({s for _,s,_ in signs}):continue
        dirs=[(ROLES.index(k),1 if sign=="up" else -1) for k,sign,_ in signs]
        # Refine the broad change anchor to the joint local edge. A short
        # pre-pass alone is insufficient: the sustained checks above still
        # have to pass on every relevant voice/backing group.
        def edge(j):
            a=_median(rows[j-4:j]);b=_median(rows[j:j+4])
            return sum(min(23.,max(-6.,sign*((b[k]-b[0])-(a[k]-a[0])))) for k,sign in dirs)
        at=max(range(i-3,i+6),key=lambda j:(edge(j),-abs(j-i)))
        p=round(at*BIN_S,3)
        quiet=max(pre[0],post[0])<=-14. and abs(pre[0]-post[0])<=5.5
        proposals.append((sum(min(d,30.) for _,_,d in signs),p,tuple(k+":"+s for k,s,_ in signs),quiet))
    used=[]
    for _,p,signs,quiet in sorted(proposals,key=lambda z:(-z[0],z[1])):
        # Two different sustained exchanges, e.g. instruments entering
        # and then percussion/backing trading, are not one recurring motif.
        if all(abs(p-q)>=(8. if set(signs)&set(s) else 5.0) for q,s in used):
            used.append((p,signs))
            result.append(Cue("texture",round(p+.35,3),round(p+3.85,3),p,signs,quiet_context=quiet))
        if len(result)>=limit:break
    return tuple(sorted(result,key=lambda c:c.start))


def rapid_bass(body,rows,limit=MAX_GROOVES,max_attacks=24000):
    """Find recurring lower part, but publish slow phrase hints (~5–7s apart).

    A rhythmically sparse song keeps using the original slow-wave detector.
    Raw attack timestamps are never used as output triggers individually.
    """
    n=body["timebase"]["frames"]
    bass=_rows(body["sources"]["bass"]["dynamics"],n,LEVEL_COLUMNS,HOP,
               "rms_dbfs","relative_mix_db")
    samples=body["sources"]["bass"]["amplitude_attacks_samples"]
    if type(samples) is not list or len(samples)>max_attacks:return ()
    def near(a,b,col):
        seq=bass[max(0,round(a*25)):max(0,round(b*25))]
        return median(_db(v[col]) for v in seq) if seq else -98.
    kicks=[]
    for sample in samples:
        if type(sample) is not int or not 0<sample<n:continue
        t=sample/RATE
        if (t<.35 or t>n/RATE-.35 or kicks and t-kicks[-1]<.31
                or near(t+.02,t+.24,0)<-47. or near(t+.02,t+.24,1)<-20.
                or near(t+.02,t+.24,0)-near(t-.25,t-.04,0)<4.0):
            continue
        kicks.append(t)
    out=[];skip=-20.
    for i in range(19,len(rows)-12):
        p=i*BIN_S
        if p<skip:continue
        a=bisect_left(kicks,p-3.6);b=bisect_left(kicks,p)
        local=kicks[a:b]
        if len(local)<3 or not .34<=median(y-x for x,y in zip(local,local[1:]))<=1.35:continue
        curr=rows[i-15:i]
        if sum(r[2]>=max(-46.,r[0]-20.) for r in curr)<5:continue
        # A short future window is exact prepared-track evidence; don't
        # announce a groove already entirely over.
        if sum(r[2]>=max(-48.,r[0]-22.) for r in rows[i:i+12])<3:continue
        on=round(p,3);end=min(n/RATE,round(p+3.6,3))
        if end-on<1.2:continue
        rest=rows[i:i+12]
        quiet=median(r[0] for r in curr)<=-16. and median(r[0] for r in rest)<=-16.
        out.append(Cue("bass-bed",on,end,on,("bass",),quiet_context=quiet))
        skip=p+6.0
        if len(out)>=limit:break
    return tuple(out)


def plan_from_body(track,uid,body,*,long_duration=None):
    if long_duration is None:
        cut_limit,texture_limit,groove_limit,attack_limit=MAX_CUTS,MAX_TEXTURES,MAX_GROOVES,24000
    else:
        seconds=body["timebase"]["frames"]/RATE
        if not 1200<seconds<=5100 or seconds!=long_duration:raise ValueError("unapproved long arrangement duration")
        # Preserve short-track event density and all detector spacing/gates.
        # Even cut count keeps withdrawal/return pairs bounded.
        cut_limit=2*ceil((MAX_CUTS/2)*seconds/1200)
        texture_limit=ceil(MAX_TEXTURES*seconds/1200)
        groove_limit=ceil(MAX_GROOVES*seconds/1200)
        attack_limit=ceil(24000*seconds/1200)
    raw=_atomic_rows(body)
    rows=_dense(body,raw)
    checkpoint()
    primary_cuts=dropouts(rows,raw,cut_limit)
    cuts=tuple(sorted((*primary_cuts,*multi_withdrawals(rows,primary_cuts,cut_limit)),key=lambda e:e.start))[:cut_limit]
    return Arrangement(track,uid,cuts,texture_changes(rows,cuts,texture_limit),rapid_bass(body,rows,groove_limit,attack_limit))


class ArrangementView(PrimaryCueView):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,share_role="arrangement",plan_builder=plan_from_body,plan_has=lambda p:bool(p.events),**kwargs)

@dataclass(frozen=True,slots=True)
class ArrangementPatch:
    pixels: tuple
    offset: int
    boundary: int
    colors: tuple
    observed_pair: bool
    cue: Cue
    stage: int

    def public(self):
        return self.cue.public()|dict(offset=self.offset,boundary=self.boundary,colors=self.colors,
                                    observed_pair=self.observed_pair,stage=self.stage)


def accent_existing(payload,f,cue,*,position,age,room):
    """Move one already present spatial boundary without changing RLE order or level."""
    from itertools import groupby
    from send_policy import protected
    if (type(cue) is not Cue or type(position) not in (float,int) or not cue.start-_lead(cue)<=position<cue.end
            or type(age) not in (float,int) or not 0<=age<=.18 or protected(f)
            or f.get("weak_mix_texture") or f.get("ai_downbeat") or not f.get("direct_fill")
            or type(f.get("ai_left")) not in (float,int) or f["ai_left"]<.43+age
            or type(payload) not in (list,tuple) or len(payload)!=200
            or type(room) not in (tuple,list) or len(room)!=3
            or any(type(v) is not int for v in room) or not 0<room[0]<room[1]<room[2]==200):
        return None
    if cue.kind in ("texture","bass-bed") and cue.quiet_context and f.get("ai_section") in (
            "start","intro","silence","quiet","break"):
        return None
    if cue.kind=="bass-bed":
        found=f.get("instrument_layers")
        layer=found.get("bass") if type(found) is dict else None
        body=layer.get("body") if type(layer) is dict else None
        if (type(layer) is not dict or layer.get("active") is not True
                or type(body) not in (int,float) or not .18<=body<=1.):
            return None
    phase=max(0.,(position-cue.start)/max(.20,cue.end-cue.start))
    stage=int(phase>=.57) if cue.kind=="bass-bed" else 0
    center=room[0]+(room[1]-room[0])*({"layer-gap":.52,"layer-return":.63,"texture":.40,
                                      "bass-bed":.23+.48*phase}[cue.kind])
    amount=({"layer-gap":11,"layer-return":12,"texture":15,
             "bass-bed":max(6,round(13*sin(pi*phase)))}[cue.kind])
    groups=[];pos=0
    for c,g in groupby(payload):
        if type(c) is not str or len(c)!=7 or c[0]!="#":return None
        try:cv=tuple(bytes.fromhex(c[1:]))
        except ValueError:return None
        if len(cv)!=3:return None
        n=sum(1 for _ in g);groups.append((pos,pos+n,c,cv));pos+=n
    # Only compact already approved windows; don't use long alternating special strips.
    if not 2<=len(groups)<=14:return None
    choices=[]
    for (lo,cut,l,x),(_,hi,r,y) in zip(groups,groups[1:]):
        if (not room[0]-10<=cut<=room[1]+10 or not 0<sum(x)<=7 or sorted(x)!=sorted(y)
                or x[0]!=y[0] or (x[1],x[2])!=(y[2],y[1])):
            continue
        known=False  # No hardware-specific pair shipped.
        prefer_l=(x[2]>x[1]) if cue.kind in ("layer-gap","bass-bed") and not stage else (x[1]>x[2])
        a=max(lo+5,room[0]);b=min(hi-5,room[1])
        if a>b:continue
        delta=min(b,cut+amount)-cut if prefer_l else max(a,cut-amount)-cut
        # A boundary outside the heart of the area cannot consume LEDs
        # in another physical zone just to make the effect noticeable.
        low,high=sorted((cut,cut+delta))
        if not room[0]<=low<high<=room[1] or not 5<=abs(delta)<=amount:continue
        choices.append((not known,abs(cut-center),-abs(delta),cut,delta,l,r))
    if not choices:return None
    unverified,_,__,cut,delta,l,r=min(choices)
    a,b=sorted((cut,cut+delta))
    pixels=tuple(payload[:a])+((l if delta>0 else r),)*(b-a)+tuple(payload[b:])
    return ArrangementPatch(pixels,delta,cut,(l,r),not unverified,cue,stage)
