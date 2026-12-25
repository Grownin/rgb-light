"""Default-off offline candidate plans for the 25 proposed colour treatments.

Only consumes validated, existing C/6s transcript data. No audio/model/device I/O,
no new commands, no changes to the original renderer or sender. A candidate is
NOT permission to send; compile_effect requires an exact external authorization
and current acknowledged route/timing/palette evidence.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
from math import isfinite
from statistics import median

from primary_analysis import HOP, RATE, LEVEL_COLUMNS, PITCH_COLUMNS, PITCH_BIN, GUITAR_COLUMNS, GUITAR_HOP, stereo_columns
from primary_cues_012 import PrimaryCueView, _rows, make_primary_plan
from arrangement_013 import plan_from_body as arrangement_plan
from envelope_wave_012 import plan_from_body as envelope_plan
from pilot_forms import ROOT
from send_policy import protected, packet_bin
from color_zones import quiet_bulk_slot
from original_composition import _instrument_protected
from spatial_dwell_025 import ordinary, shape

ROLES=("vocals","bass","drums","guitar","piano","other")
ALL_IDS=frozenset(range(1,26))
DEFAULT_ENABLED=frozenset()
PRIORITY=(8,15,16,20,21,22,1,2,3,4,5,6,7,9,10,11,12,13,14,17,18,19,23,24,25)
NAMES=("Клавишный остров","Голос и клавиши","Бас и клавиши","Гитара и вокал","Два стереополя","Стерео-объём","Гитарный регистр","Подпись гитарного риффа","Гитарная паутина","Высота вокальной зоны","Вокальная дуга","Дыхание вокала","Голос над басом","Ударная стена","Бас без ударной стены","Басовый рисунок 2:1","Басовая фраза","Оставшийся слой","Возврат слоёв","Перенос фактуры","Полислойное сжатие","Два тихих слоя","Тихий хвост","Знак перкуссии","Возвращение темы")
QUIET=frozenset(("intro","outro","start","end","silence","drop","break","breakdown","quiet"))
# Fixed 200-LED reference geometry for experimental candidate scoring. Not a measured room or speaker layout.
ROOM=(47,111,200)
GEO={
 "desk":(47,153), "room":(47,64,89), "ceiling":(111,89),
 "narrow":(80,40,80),"tails":(24,152,24),"island":(65,24,111),
 "wide":(67,33,67,33),"six":(33,34,33,33,34,33),"half":(100,100)
}
WIN=2.
MIN_WINDOW=1.1
MAX_TRACK=5100.

def num(v):return type(v) in (int,float) and isfinite(v)
def med(v):
    vals=[x for x in v if num(x)]
    return median(vals) if vals else None
def unit(v,a,b):return num(v) and a<=v<=b
def enabled_ids(ids):
    if not isinstance(ids,(list,tuple,set,frozenset)) or any(type(i) is not int or i not in ALL_IDS for i in ids):
        return frozenset()
    return frozenset(ids)

@dataclass(frozen=True,slots=True)
class Section:
    index:int
    start:float
    end:float
    label:str
    @property
    def key(self):return (self.index, self.start, self.end, self.label)

@dataclass(frozen=True,slots=True)
class Level:
    rms:float|None=None
    relative:float|None=None
    state:str="unknown" # active/weak/unknown; unknown is NOT an absent instrument
    pan:float|None=None
    width:float|None=None
    corr:float|None=None
    stereo:bool=False
    @property
    def active(self):return self.state=="active"
    @property
    def weak(self):return self.state=="weak"
    @property
    def directional(self):
        return self.stereo and unit(self.pan,-1,1) and unit(self.width,.075,.76) and unit(self.corr,-.22,1)

@dataclass(frozen=True,slots=True)
class Window:
    start:float
    end:float
    levels:tuple # exactly mix then ROLES
    tonal:bool=False
    centroid:float|None=None
    register:str|None=None
    percussion:tuple=()
    def level(self,k):return self.levels[("mix",*ROLES).index(k)]
    def active(self,k):return self.level(k).active
    def weak(self,k):return self.level(k).weak
    @property
    def roles(self):return tuple(k for k in ROLES if self.active(k))
    @property
    def audible(self):return self.level("mix").active and unit(self.level("mix").rms,-55,20)
    @property
    def piano_detail(self):
        p=self.level("piano")
        # Separation evidence, NOT an instrument classifier. Abstain when
        # the estimated piano role is very weak compared with competing layers.
        other=[self.level(k).rms for k in ("guitar","other")]
        return self.active("piano") and num(p.rms) and all(num(x) for x in other) and p.rms>=max(other)-12.

@dataclass(frozen=True,slots=True)
class ActivitySpan:
    role:str
    start:float
    confirmed:float
    end:float
    exit_confirmed:float|None

@dataclass(frozen=True,slots=True)
class Repeat:
    confirmed:float
    reference:float

@dataclass(frozen=True,slots=True)
class Evidence:
    duration:float
    sections:tuple
    windows:tuple
    spans:tuple=()
    primary:tuple=()
    repeats:tuple=()
    cuts:tuple=()
    texture:tuple=()
    grooves:tuple=()
    pulses:tuple=()
    fades:tuple=()
    calm:tuple=()

@dataclass(frozen=True,slots=True)
class Candidate:
    effect_id:int
    event_id:str
    start:float
    end:float
    evidence:float
    section:Section
    geometry:tuple
    flip:bool
    detail:str
    predecessor:str|None=None # causal response only to an actually ACKed previous event
    def public(self):
        return dict(id=self.effect_id,event_id=self.event_id,name=NAMES[self.effect_id-1],
                    start_s=self.start,end_s=self.end,evidence_s=self.evidence,section=self.section.key,
                    geometry=self.geometry,flip=self.flip,source=self.detail,predecessor=self.predecessor)

@dataclass(frozen=True,slots=True)
class EffectPlan:
    track:str
    uid:str
    duration:float
    events:tuple
    starts:tuple
    def candidates_at(self,position_s,enabled=DEFAULT_ENABLED):
        on=enabled_ids(enabled)
        if not on or not unit(position_s,0,self.duration):return ()
        # All candidates last <=6 seconds, binary search avoids per-frame full scan.
        a=bisect_right(self.starts,position_s-6.001)
        b=bisect_right(self.starts,position_s)
        eligible=[e for e in self.events[a:b] if e.effect_id in on and e.start<=position_s<e.end]
        return tuple(sorted(eligible,key=lambda e:(PRIORITY.index(e.effect_id),-e.start,e.event_id)))

def _sections(body,duration):
    r=[]
    if body["rhythm"]["tick_rate"]!=100:return ()
    source=body["rhythm"]["segments"]
    if not isinstance(source,list) or len(source)>20000:raise ValueError("unbounded sections")
    for i,s in enumerate(source):
        if not isinstance(s,(tuple,list)) or len(s)!=3:continue
        a,b,label=s
        if type(a) is not int or type(b) is not int or not 0<=a<b<=duration*100+.5 or type(label) is not str or not label:continue
        r.append(Section(i,a/100,b/100,label))
    # The C map may have degenerate/overlapping segments: never guess which is
    # authoritative or permit geometry during the ambiguous overlap.
    bad=set();previous=None
    r.sort(key=lambda s:(s.start,s.end,s.index))
    for current in r:
        if previous is not None and current.start<previous.end:
            bad.update((previous.index,current.index))
        if previous is None or current.end>previous.end:previous=current
    return tuple(s for s in r if s.index not in bad)

def _slice(rows,a,b,hop):
    return rows[int(round(a*RATE/hop)):int(round(b*RATE/hop))]

def read_evidence(track,uid,body,*,long_duration=None):
    """Extract bounded cue windows from body already verified by the 6s reader."""
    if not isinstance(body,dict) or body.get("uid")!=uid or body.get("alignment",{}).get("status")!="supported":
        raise ValueError("unverified primary")
    n=body["timebase"]["frames"]; duration=n/RATE
    if not 0<duration<=MAX_TRACK or (duration>1200 and duration!=long_duration):
        raise ValueError("unapproved duration")
    s=body["sources"]
    if set(s)!={"mix",*ROLES}:raise ValueError("unsupported role set")
    levels={}; acts={}; stereo={}; stereo_ok={}
    for role in ("mix",*ROLES):
        src=s[role]
        levels[role]=_rows(src["dynamics"],n,LEVEL_COLUMNS,HOP,"rms_dbfs","relative_mix_db")
        acts[role]=_rows(src["activity"],n,(("signal_evidence",1),("amplitude_attacks_trailing_1s",1)),HOP,"signal_evidence")
        sf=src["full_stereo"]
        stereo_ok[role]=sf is True and src["summary"].get("stereo_kind")=="stereo-variable"
        if stereo_ok[role]:
            stereo[role]=_rows(src["stereo"],n,stereo_columns(sf),HOP,"wide_pan_causal400ms","wide_width_causal400ms","wide_correlation_causal400ms")
    g=s["guitar"]["guitar_signature"]
    tone=_rows(g["data"],n,GUITAR_COLUMNS,GUITAR_HOP,"peak_tonality","centroid_hz") if g.get("status")=="spectral-evidence" else ()
    p=body["pitch"]
    pitch=_rows(p["data"],n,PITCH_COLUMNS,PITCH_BIN,"f0_hz","model_voiced_probability","support_fraction","song_register") if p.get("status")=="supported" and p.get("method")=="librosa.pyin" and "data" in p else ()
    per={}
    for typ in ("hat","tom","cymbal"):
        ticks=body["rhythm"]["percussion"][typ]["agreed_ticks"]
        per[typ]=Counter(((a+b)//2)//200 for a,b in ticks if all(type(x) is int and 0<=x<=n/RATE*100+.5 for x in (a,b)) and abs(a-b)<=5)
    windows=[]
    for i in range(int(duration//WIN)):
        a,b=i*WIN,(i+1)*WIN; rows=[]
        for role in ("mix",*ROLES):
            lr=_slice(levels[role],a,b,HOP); sr=_slice(acts[role],a,b,HOP)
            db=med(x[0] for x in lr); rel=med(x[1] for x in lr)
            valid=len([x for x in lr if num(x[0]) and (role=="mix" or num(x[1]))])>=40 and len([x for x in sr if unit(x[0],0,2)])>=40
            support=sum(x[0]==2 for x in sr)
            state="unknown"
            if valid and num(db):
                if role=="mix" and db>-55 or role!="mix" and unit(db,-52,20) and unit(rel,-18,40) and support>=35:state="active"
                elif role!="mix" and (db<-55 or num(rel) and rel<-26) and support<=15:state="weak"
            vals=_slice(stereo.get(role,()),a,b,HOP)
            pvals=[x for x in vals if len(x)==3 and all(num(v) for v in x)]
            st=stereo_ok[role] and len(pvals)>=35
            pan,width,corr=(med(x[j] for x in pvals) for j in range(3)) if st else (None,None,None)
            rows.append(Level(db,rel,state,pan,width,corr,st))
        gvals=_slice(tone,a,b,GUITAR_HOP)
        gt=[x for x in gvals if unit(x[0],.40,1.) and unit(x[1],30,14000)]
        tonal=len(gt)>=13 and rows[1+ROLES.index("guitar")].active
        pvals=_slice(pitch,a,b,PITCH_BIN)
        reg=[x[3] for x in pvals if unit(x[0],65,1000) and unit(x[1],.80,1) and unit(x[2],.38,1) and unit(x[3],0,1)]
        rv=med(reg) if len(reg)>=14 and max(reg)-min(reg)<=.35 else None
        register=None if rv is None else "low" if rv<=.35 else "high" if rv>=.65 else "mid"
        percussion=tuple(k for k in ("hat","tom","cymbal") if per[k][i]>=3 and rows[1+ROLES.index("drums")].active)
        windows.append(Window(a,b,tuple(rows),tonal,med(x[1] for x in gt) if tonal else None,register,percussion))
    spans=[]
    for role in ROLES:
        for x in s[role]["activity_spans"]:
            a,c,b=(x[k]/RATE for k in ("start_sample","entry_confirmed_sample","end_sample"))
            end=x["exit_confirmed_sample"]
            if 0<=a<c<=b<=duration:
                spans.append(ActivitySpan(role,a,c,b,None if end is None else end/RATE))
    pri=make_primary_plan(track,uid,body,long_duration=long_duration).events
    repeats=[]
    for x in g.get("recurrence",()):
        if not isinstance(x,dict) or x.get("kind")!="riff-like-recurrence" or not unit(x.get("similarity"),.9,1):continue
        a,b,ref,e=(x.get(k) for k in ("start_sample","end_sample","reference_start_sample","evidence_ready_sample"))
        if all(type(z) is int for z in (a,b,ref,e)) and 0<=ref<a<b==e<=n and 62000<=b-a<=75500 and ref+b-a<=a:
            repeats.append(Repeat(e/RATE,ref/RATE))
    arr=arrangement_plan(track,uid,body,long_duration=long_duration)
    env=envelope_plan(track,uid,body,long_duration=long_duration)
    return Evidence(duration,_sections(body,duration),tuple(windows),tuple(spans),tuple(pri),tuple(repeats),
                    arr.cuts,arr.texture,arr.grooves,env.pulses,env.fades,env.calm)

def _orientation(role):return {"bass":("desk",False),"drums":("wide",False),"vocals":("ceiling",False),
                              "guitar":("room",False),"piano":("room",True),"other":("half",True)}.get(role,("room",False))
def _stable_motif(uid,ref):
    h=sha256((uid+":"+str(round(ref*1000))).encode()).digest()
    return ("wide" if h[0]&1 else "room",bool(h[1]&1))

def candidate_plan(track,uid,E):
    """Pure evidence→bounded candidates. Enabled settings deliberately do not affect the plan."""
    if type(E) is not Evidence or not unit(E.duration,0.001,MAX_TRACK):raise ValueError("bad evidence")
    sec_starts=tuple(x.start for x in E.sections)
    last=defaultdict(lambda:-100.)
    events=[]
    def section(t):
        i=bisect_right(sec_starts,t)-1
        if i<0:return None
        s=E.sections[i]
        return s if s.start<=t<s.end and s.label not in QUIET else None
    def w_at(t):
        i=int(t//WIN)
        return E.windows[i] if 0<=i<len(E.windows) and E.windows[i].start<=t<E.windows[i].end else None
    def emit(no,start,end,evidence,geom,flip=False,detail="",predecessor=None):
        if not all(num(t) for t in (start,end,evidence)) or geom not in GEO:return None
        start=max(start,evidence)
        s=section(start)
        if s is None:return None
        start=max(start,s.start+.65)
        end=min(end,s.end-.65,E.duration,start+6.)
        # A named section/cue is not itself evidence of audible music. A
        # hidden silence can be labelled verse. Never carry optional colours
        # across an unknown/inaudible two-second bin, even for an existing cue.
        walk=start
        while walk<end-1e-8:
            w=w_at(walk)
            if w is None or not w.audible:
                end=walk;break
            walk=min(end,w.end)
        if end-start+1e-8<MIN_WINDOW or start-last[no]<4.-1e-8:return None
        # Stay inside the exact section for the entire event, and within the
        # bound of the particular detector, not a future matching label.
        event=Candidate(no,f"{uid}:{no}:{round(start*1000)}",start,end,evidence,s,GEO[geom],bool(flip),detail,predecessor)
        last[no]=start;events.append(event);return event
    W=E.windows
    def stable(no,predicate,geom,detail,choose=None,state=None):
        # At least two consecutive 2s evidence bins, so one completed bin
        # establishes evidence and the following independent bin remains valid.
        i=0
        while i<len(W)-1:
            s=section(W[i].start+.001)
            if s is None or section(W[i].end-.001)!=s or not W[i].audible or not predicate(W[i]):i+=1;continue
            v=state(W[i]) if state else None
            j=i+1
            while (j<len(W) and W[j].audible and W[j].start==W[j-1].end and section(W[j].end-.001)==s
                   and predicate(W[j]) and (state is None or state(W[j])==v)):j+=1
            if j-i>=2:
                g,fl=choose(W[i]) if choose else (geom,False)
                emit(no,W[i].end,W[j-1].end,W[i].end,g,fl,detail)
            i=j
    def relation(w,one,two):
        if not (w.active(one) and w.active(two)):return None
        a,b=w.level(one),w.level(two)
        return a.rms-b.rms if num(a.rms) and num(b.rms) else None
    def transition(no,condition,detail,geom):
        # Previous / confirmed current / one stable following bin. Condition
        # supplies stable sign/geometry only when all required roles qualify.
        for i in range(1,len(W)-1):
            a,b,c=W[i-1:i+2]
            ss=section(a.start+.001)
            if ss is None or section(c.end-.001)!=ss or not all(x.audible for x in (a,b,c)):continue
            q=condition(a,b,c)
            if q is not None:emit(no,b.end,c.end,b.end,geom(q),bool(q),detail)
    def exchange(one,two,minimum):
        def f(a,b,c):
            values=tuple(relation(w,one,two) for w in (a,b,c))
            if not all(num(x) for x in values):return None
            x,y,z=values
            if x<=-minimum and y>=minimum and z>=minimum:return True
            if x>=minimum and y<=-minimum and z<=-minimum:return False
        return f
    # 1 piano signal with confirmed entrance and preceding independently weak bin.
    for x in E.spans:
        if x.role!="piano":continue
        pre=w_at(int(x.start//WIN)*WIN-WIN+.001);curr=w_at(max(x.confirmed,x.start+2.));later=w_at(curr.end+.001) if curr else None
        if pre and curr and later and pre.weak("piano") and curr.piano_detail and later.piano_detail:
            emit(1,max(x.confirmed,curr.end),min(x.end,later.end),curr.end,"room",detail="piano confirmed span+6s relative level")
    def pv(a,b,c):
        return exchange("piano","vocals",3.)(a,b,c) if all(w.piano_detail for w in (a,b,c)) else None
    transition(2,pv,"piano/vocals leadership crossing",lambda q:"room" if q else "ceiling")
    stable(3,lambda w:w.piano_detail and w.active("bass"),"ceiling","piano/bass simultaneous role evidence")
    transition(4,exchange("guitar","vocals",4.),"guitar/voice leadership crossing",lambda q:"desk" if q else "ceiling")
    def stereo_opposed(w):
        a,b=w.level("guitar"),w.level("vocals")
        return a.active and b.active and a.directional and b.directional and a.pan*b.pan<0 and min(abs(a.pan),abs(b.pan))>=.20
    stable(5,stereo_opposed,"room","opposed stems, signed stereo pan",
           lambda w:("room",w.level("guitar").pan>0),state=lambda w:w.level("guitar").pan>0)
    def width_change(a,b,c):
        x,y,z=(w.level("mix") for w in (a,b,c))
        if not all(q.stereo and unit(q.width,0,.76) and unit(q.corr,-.22,1) for q in (x,y,z)):return None
        if min(y.width,z.width)-x.width>=.12:return True
        if x.width-max(y.width,z.width)>=.12:return False
    transition(6,width_change,"sustained stereo mix width change",lambda q:"room" if q else "narrow")
    cents=sorted(w.centroid for w in W if w.tonal and num(w.centroid))
    if len(cents)>=4:
        low,high=cents[(len(cents)-1)//4],cents[((len(cents)-1)*3)//4]
        if high>=low*1.12:
            def lift(a,b,c):
                if all(w.tonal and num(w.centroid) for w in (a,b,c)) and a.centroid<=low and min(b.centroid,c.centroid)>=high:return True
            transition(7,lift,"guitar spectral centroid relative quartiles",lambda q:"ceiling")
    repeat_by={round(x.confirmed*1000):x for x in E.repeats}
    for p in E.primary:
        if p.kind!="guitar-repeat":continue
        r=next((repeat_by.get(p.evidence_ms+d) for d in (0,-1,1) if p.evidence_ms+d in repeat_by),None)
        if r:
            g,flip=_stable_motif(uid,r.reference)
            emit(8,p.start_ms/1000,p.end_ms/1000,p.evidence_ms/1000,g,flip,"guitar recurrence exact reference")
    stable(9,lambda w:w.tonal and w.active("guitar") and w.weak("vocals") and w.weak("drums"),"six","tonal guitar, weak vocal/drum role")
    stable(10,lambda w:w.active("vocals") and w.register in ("low","mid","high"),"room","supported relative vocal register",
           lambda w:({"low":"desk","mid":"room","high":"ceiling"}[w.register],False),state=lambda w:w.register)
    pitch=[x for x in E.primary if x.kind in ("pitch-up","pitch-down")]
    for a,b in zip(pitch,pitch[1:]):
        t,u=a.start_ms/1000,b.start_ms/1000
        if a.kind!=b.kind and 4<=u-t<=12 and section(t) is not None and section(t)==section(u):
            x=emit(11,t,a.end_ms/1000,a.evidence_ms/1000,"island" if a.kind=="pitch-up" else "room",a.kind=="pitch-down","paired pitch contour")
            if x:emit(11,u,b.end_ms/1000,b.evidence_ms/1000,"room" if b.kind=="pitch-down" else "island",b.kind=="pitch-down","paired contour response",x.event_id)
    vocals=[x for x in E.spans if x.role=="vocals"]
    for a,b in zip(vocals,vocals[1:]):
        if a.exit_confirmed is None or b.start-a.end<2.5:continue
        w=w_at(a.exit_confirmed+WIN)
        if w and w.audible and w.weak("vocals") and any(w.active(k) for k in ROLES if k!="vocals"):
            emit(12,w.end,b.start,w.end,"island",detail="vocal activity gap, backing retained")
    stable(13,lambda w:w.active("vocals") and w.active("bass") and w.weak("guitar"),"tails","voice/bass with weak guitar")
    stable(14,lambda w:w.active("drums") and unit(w.level("drums").relative,-7,40) and w.active("guitar"),"wide","drum-rich guitar backdrop")
    stable(15,lambda w:w.active("bass") and w.weak("drums"),"half","sustained bass with weak drums")
    for x in E.grooves:
        w=w_at(x.start)
        if x.kind=="bass-bed" and w and w.active("bass") and w.active("drums"):
            # Existing arrangement proof uses future windows; use completed
            # 2s stem bin rather than begin the effect at an unconfirmed onset.
            emit(16,max(x.start,w.end),x.end,max(x.evidence,w.end),"wide",detail="confirmed bass-bed under active drums")
    chains=[];chain=[]
    for p in E.pulses:
        if chain and not 2.2<=p.onset-chain[-1].onset<=6.2:
            chains.append(chain);chain=[]
        chain.append(p)
    if chain:chains.append(chain)
    for seq in chains:
        if len(seq)<3:continue
        usable=[p for p in seq if p.end-max(p.start,p.chain_proof)>=MIN_WINDOW]
        if len(usable)<2:continue
        a,b=usable[0],usable[-1]
        x=emit(17,a.start,a.end,a.chain_proof,"narrow",detail="first confirmed bass-chain stage")
        if x:emit(17,b.start,b.end,b.chain_proof,"room",True,"confirmed bass-chain release stage",x.event_id)
    gaps={}
    for x in E.cuts:
        if x.kind=="layer-gap" and len(x.changes)>=2 and 1<=len(x.remains)<=2:
            g,fl=_orientation(x.remains[0])
            y=emit(18,x.start,x.end,x.evidence,g,fl,"matched layer withdrawal survivor")
            if y:gaps[(x.changes,x.remains)]=(x,y)
        elif x.kind=="layer-return" and (x.changes,x.remains) in gaps:
            a,y=gaps.pop((x.changes,x.remains))
            if .20<=x.start-a.end<=.45:
                g,fl=_orientation(x.changes[0])
                emit(19,x.start,x.end,x.evidence,g,not fl,"matched layer return",y.event_id)
    for x in E.texture:
        changes=[z.split(":",1) for z in x.changes if isinstance(z,str) and ":" in z]
        up=[r for r,d in changes if r in ROLES and d=="up"]
        dn=[r for r,d in changes if r in ROLES and d=="down"]
        if up and dn and not x.quiet_context:
            g,fl=_orientation(up[0])
            emit(20,x.start,x.end,x.evidence,g,fl,"signed 6s texture reweighting")
    stable(21,lambda w:len(w.roles)>=4,"six","four or more supported stem roles")
    stable(22,lambda w:len(w.roles)>=2 and unit(w.level("mix").rms,-45,-20),"room","two quiet but audible roles")
    for x in E.fades:
        w=w_at(max(x.evidence,x.bottom))
        if w and unit(w.level("mix").rms,-53,-20):
            emit(23,max(x.bottom,w.end),x.last,max(x.evidence,w.end),"ceiling",detail="audible tail after independently confirmed fade bottom")
    stable(24,lambda w:w.active("drums") and bool(w.percussion),"island","agreed secondary percussion window",
           lambda w:("tails" if "cymbal" in w.percussion else "island",False))
    # Same UID, distinct unambiguous C sections: stable two-bin stem profile,
    # not a reconstructed song or audio recurrence. Six-dimensional active set
    # and relative mix balance, no forecast past a section boundary.
    references=[];matched_sections=set()
    for i in range(len(W)-1):
        a,b=W[i:i+2]
        s=section(a.start+.001)
        if not s or section(b.end-.001)!=s or not a.audible or not b.audible or len(a.roles)<2 or a.roles!=b.roles:continue
        av=[a.level(k).relative for k in a.roles];bv=[b.level(k).relative for k in a.roles]
        if not all(num(v) for v in (*av,*bv)) or max(abs(x-y) for x,y in zip(av,bv))>4:continue
        profile=tuple((x+y)/2 for x,y in zip(av,bv))
        # One compact reference per C section and supported role set, bounded.
        prior=next((r for r in references if r[0]!=s.index and r[1]==a.roles and max(abs(x-y) for x,y in zip(r[2],profile))<=3),None)
        if prior and s.index not in matched_sections:
            g,fl=_stable_motif(uid,prior[3])
            if emit(25,a.end,b.end,a.end,g,fl,"similar six-role profile in distinct C sections"):
                matched_sections.add(s.index)
        if not any(r[0]==s.index and r[1]==a.roles for r in references):references.append((s.index,a.roles,profile,a.start))
    # All events have bounded span and immutable geometry. Sort because each
    # source detector emits independently, not by global chronology.
    ev=tuple(sorted(events,key=lambda x:(x.start,PRIORITY.index(x.effect_id),x.event_id)))
    return EffectPlan(track,uid,E.duration,ev,tuple(e.start for e in ev))

def make_effect_plan(track,uid,body,*,long_duration=None):
    return candidate_plan(track,uid,read_evidence(track,uid,body,long_duration=long_duration))

class EffectCandidateView(PrimaryCueView):
    """Existing fingerprint/alignment guards. Recovery-variant types unsupported
    by existing weak-interval restrict_plan fail closed, not bypassed."""
    def __init__(self,*args,**kwargs):
        super().__init__(*args,plan_builder=make_effect_plan,plan_has=lambda p:bool(p.events),**kwargs)

@dataclass(frozen=True,slots=True)
class Permit:
    """Explicit witness from future sender adapter; never manufactured here."""
    track:str
    uid:str
    epoch:object
    current_epoch:object
    wire_epoch:object
    section_key:tuple
    brightness:int
    current_brightness:int
    room:tuple
    route:str # existing_bulk or fill_to_bulk
    due:bool
    route_allowed:bool
    wire_acknowledged:bool
    lane_fresh:bool
    palette_approved:bool
    palette_proof:str # real independently authorized profile pair id, not guessed
    pair:tuple
    generated:float
    now:float
    allowed_until:float
    bulk_cost:float
    fill_cost:float
    rapid_return:float
    hold:float
    since_last_spatial:float
    predecessor_ack:str|None=None
    predecessor_epoch:object=None
    event_id:str|None=None  # exact reservation from current sender adapter
    runs:int|None=None

@dataclass(frozen=True,slots=True)
class Proposal:
    event_id:str
    effect_id:int
    pixels:tuple
    route:str
    hold:float
    reserve:float
    deadline:float
    palette_proof:str
    def public(self):
        return dict(event_id=self.event_id,effect_id=self.effect_id,route=self.route,hold_s=self.hold,reserve_s=self.reserve,
                    deadline=self.deadline,palette_proof=self.palette_proof)

def compile_effect(candidate,*,plan,position_s,features,base,intent,permit,enabled=DEFAULT_ENABLED):
    """Return (proposal, reason), not a command. Explicit approval and ordinary
    timing are necessary but not sufficient to transmit: sender must recheck
    all original gates immediately before applying this suggestion."""
    if type(candidate) is not Candidate or type(plan) is not EffectPlan:return None,"bad_candidate"
    if candidate.effect_id not in enabled_ids(enabled):return None,"disabled"
    if candidate not in plan.candidates_at(position_s,enabled):return None,"stale_cue"
    p=permit
    if type(p) is not Permit:return None,"missing_permit"
    if (p.track!=plan.track or p.uid!=plan.uid or p.epoch is None or p.epoch!=p.current_epoch or p.epoch!=p.wire_epoch
        or p.section_key!=candidate.section.key or p.room!=ROOM or type(p.brightness) is not int or not 1<=p.brightness<=3
        or type(p.current_brightness) is not int or p.brightness!=p.current_brightness):
        return None,"stale_identity"
    if (p.due is not True or p.route_allowed is not True or p.wire_acknowledged is not True
        or p.event_id!=candidate.event_id or type(p.runs) is not int or p.runs!=len(candidate.geometry)):
        return None,"route_unproven"
    if (p.palette_approved is not True or type(p.palette_proof) is not str or len(p.palette_proof)!=24 or
        any(c not in "0123456789abcdef" for c in p.palette_proof)):
        return None,"optical_unapproved"
    if candidate.predecessor and (p.predecessor_ack!=candidate.predecessor or p.predecessor_epoch!=p.epoch):
        return None,"predecessor_not_acknowledged"
    f=features
    if not isinstance(f,dict) or not ordinary(f) or protected(f) or _instrument_protected(f) or f.get("ai_section") in QUIET or f.get("ai_downbeat") or f.get("weak_mix_texture") or f.get("weak_percussion") or f.get("percussion"):
        return None,"protected"
    if (f.get("ai_section")!=candidate.section.label or not num(f.get("ai_age")) or not num(f.get("ai_left")) or
        abs(f["ai_age"]-(position_s-candidate.section.start))>.15 or abs(f["ai_left"]-(candidate.section.end-position_s))>.15):
        return None,"section_mismatch"
    if (p.lane_fresh is not True or not all(num(x) for x in (p.generated,p.now,p.allowed_until,p.bulk_cost,p.fill_cost,p.rapid_return,p.hold,p.since_last_spatial))
        or not 0<=p.now-p.generated<=.12 or not 0<p.bulk_cost<=.36 or not 0<p.fill_cost<=.08
        or not .025<=p.rapid_return<=.25 or not .23<=p.hold<=.74 or p.since_last_spatial<1.2):
        return None,"timing_unproven"
    if not isinstance(base,(tuple,list)) or not isinstance(intent,(tuple,list)) or len(base)!=200 or len(intent)!=200:return None,"shape"
    if not isinstance(p.pair,tuple) or len(p.pair)!=2 or any(type(c) is not str or len(c)!=7 or c[0]!="#" or any(x not in "0123456789abcdef" for x in c[1:]) for c in p.pair):return None,"palette"
    a,b=p.pair
    ca,cb=(tuple(bytes.fromhex(x[1:])) for x in (a,b))
    if ca==cb or ca!=(cb[0],cb[2],cb[1]) or not 0<sum(ca)<=7 or any(intent.count(x)<18 for x in (a,b)):
        return None,"no_calculated_pair"
    if any(x not in (a,b) for x in base):return None,"mask_or_budget"
    baseline=tuple(base)
    base_runs=sum(1 for _ in groupby(baseline))
    if p.route=="existing_bulk":
        if not 2<=base_runs<=6:return None,"route_shape"
    elif p.route=="fill_to_bulk":
        if base_runs!=1 or not quiet_bulk_slot(f,p.bulk_cost,p.now-p.generated,p.wire_acknowledged,p.since_last_spatial):
            return None,"fill_slot_denied"
    else:return None,"route_shape"
    # Preserve exact per-pixel RGB multisets, all-LED nonblack mask and digital
    # intensity. B/G rotation approved independently; cannot create third hue.
    anchor=max((a,b),key=lambda c:(baseline.count(c),c==a))
    other=b if anchor==a else a
    palette=(other,anchor) if candidate.flip else (anchor,other)
    proposed=tuple(palette[i%2] for i,w in enumerate(candidate.geometry) for _ in range(w))
    if len(proposed)!=200 or not 2<=len(candidate.geometry)<=6 or packet_bin(len(candidate.geometry))!=1 or shape(proposed) is None:
        return None,"candidate_shape"
    if proposed==baseline:return None,"identical"
    if p.route=="existing_bulk" and len(candidate.geometry)>base_runs:return None,"extra_runs"
    reserve=max(.075,1.8*p.fill_cost+.025,p.rapid_return)+.018
    deadline=min(p.allowed_until,p.generated+min(f["next_kick"]/100.,f["ai_left"]),
                 p.generated+candidate.end-position_s)
    if deadline-p.now<1.1 or p.now+p.bulk_cost+p.hold+reserve>=deadline:
        return None,"window_too_short"
    return Proposal(candidate.event_id,candidate.effect_id,proposed,p.route,p.hold,reserve,deadline,p.palette_proof),"allow"
