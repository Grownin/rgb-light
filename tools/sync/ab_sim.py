"""A deterministic private-process lab for the actual C producer/sender; NEVER connect a Proxy.
A cooperative driver advances real production code at integer virtual microseconds.
"""
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
from itertools import groupby
from types import SimpleNamespace
from unittest.mock import patch
import json,threading
import engine, pilot_sync
from music_engine import HOP,RATE
from music_visuals import Renderer
from send_policy import packet_bin
from telemetry import Telemetry

SEED=407
T0=1000000
NOMINAL={"fill":42600,"compact":206400,"pairs22":630600,"steps12":736200,"alternate11":1056200,"native":150000}
def packed(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf8")
def digest(x):return sha256(packed(x)).hexdigest()
def rle(p):return [[sum(1 for _ in g),c] for c,g in groupby(p)]
def protected(c):
    return bool(any(c.get(k) for k in ("impact","drum","whole","lit","ai_cut","ai_crest")) or
                any(k in c for k in ("native_gradient","ai_gap","ai_fade","ai_relight","ai_blackout","ai_cool_tail")))
def classify(z):
    if z is None:return "unknown"
    c={x[1] for x in z};lit=c-{'#000000'}
    return "multi-lit" if len(lit)>1 else "black" if not lit else "black+one" if len(c)>1 else "mono"
def route_class(endpoint,n):
    if endpoint in ("diy_fill","color"):return "fill"
    if endpoint=="scene_effect":return "native"
    k=packet_bin(n)
    return "compact" if k<=1 else "pairs22" if k<=8 else "steps12" if k<=10 else "alternate11"

class Clock:
    def __init__(self,hops):
        self.us=0;self.hops=hops;self.next=0;self.ask=-1;self.permit=-1;self.ended=False
        self.cv=threading.Condition();self.aborted=False
    def now(self):return T0+self.us/1e6
    def source(self,stop):
        # Standardized deterministic quiet input, not a reconstruction of the recording.
        neutral=(0,)*HOP
        try:
            for i in range(self.hops):
                with self.cv:
                    self.ask=i;self.cv.notify_all()
                    if not self.cv.wait_for(lambda:self.permit>=i or stop.is_set(),30):raise RuntimeError("virtual producer timeout")
                    if stop.is_set():return
                yield neutral
        finally:
            with self.cv:self.ended=True;self.cv.notify_all()
    def advance(self,delta,flag=None):
        until=self.us+max(0,round(1e6*delta))
        while self.next<self.hops and self.next*40000<=until and not self.aborted:
            if flag is not None and flag.is_set():return
            i=self.next;self.next+=1
            with self.cv:
                if not self.cv.wait_for(lambda:self.ask>=i or self.ended,30):raise RuntimeError("virtual clock stalled")
                if self.ended:break
                self.us=i*40000;self.permit=i;self.cv.notify_all()
                if not self.cv.wait_for(lambda:self.ask>i or self.ended,30):raise RuntimeError("virtual render stalled")
        if flag is None or not flag.is_set():self.us=until

class Flag:
    def __init__(self,clock,stop=False):self.c=clock;self.value=False;self.stop=stop
    def set(self):
        self.value=True
        if self.stop:
            self.c.aborted=True
            with self.c.cv:self.c.cv.notify_all()
    def clear(self):self.value=False
    def is_set(self):return self.value
    def wait(self,s=0):
        if not self.value:self.c.advance(s,self)
        return self.value

class Trace(Telemetry):
    def __init__(self,c,comparison,radio):
        super().__init__(path=None,clock=c.now)
        self.c=c;self.comparison=comparison;self.radio=radio
        self.pool=[];self.ids={};self.intents=[];self.acks=[];self.denied=[];self.reasons=Counter()
        self.fid_now=0;self.base=None;self.last_int=None;self.src=[];self.raw=sha256();self.cues={}
        self.pending=None;self.failures=[];self.expected=[];self.late=[];self.timeline=[];self._fx={};self.shadow=[]
    def intern(self,z):
        if z is None:return None
        k=tuple((n,c) for n,c in z)
        n=self.ids.get(k)
        if n is None:n=self.ids[k]=len(self.pool);self.pool.append(z)
        return n
    def event(self,kind,ctx=None,**kw):
        # Keep the real telemetry's cue extraction & sender contract, never its disk writer.
        super().event(kind,ctx,**kw)
        ctx=ctx or {};i=ctx.get("frame_id",0);c=ctx.get("cues",{});tm=self.c.us//1000
        if kind=="generated":
            p=round(1000*ctx['position_s']);tick=round(p/10)+round(c.get('advance',0)/10)
            raw=kw.get("raw_rgb") or ()
            self.raw.update(packed((p,[[float(v).hex() for v in rgb] for rgb in raw],bool(c.get("drum")),c.get("hit"),protected(c))))
            self.cues[i]=(p,tick,bool(protected(c)),c.get("next_kick"),c.get('ai_left'))
            if protected(c):self.expected.append(p)
            sec=c.get("ai_section")
            if sec and (not self.timeline or self.timeline[-1][1]!=sec):self.timeline.append([p,sec])
        elif kind=="intent":
            self.fid_now=i;self.base=None;self.last_int=self.intern(ctx.get('rle'))
            self.intents.append([tm,i,self.last_int,self.intern(ctx.get("source_rle")),ctx.get("pattern")])
        elif kind=="sent":
            self.pending=ctx|kw
        elif kind=="failed":
            d=self.pending or {};p,t,prot,n,left=self.cues.get(i,(-1,-1,False,None,None))
            self.failures.append(dict(id=i,p=p,t=t,send=round((kw['sent_s']-T0)*1000),failed_ms=tm,
                 route=kw['route'],z=self.intern(d.get('rle')),native=d.get('native'),wire_brightness=d.get('wire_brightness'),prot=prot))
            self.reasons['ack_failure']+=1;self.denied.append([tm,i,'ack_failure'])
        elif kind in ("scheduler_veto","slot_rejected","skip"):
            reason=kw.get("reason") or ctx.get("reason") or kind
            self.reasons[reason]+=1
            if len(self.denied)<40000:self.denied.append([tm,i,reason])
        elif kind=="ack":
            d=ctx|kw;p,t,prot,n,left=self.cues.get(i,(-1,-1,False,None,None))
            z=self.intern(d.get("rle"));base=self.base if d["route"]=="bulk" and self.base is not None else z
            send=round((d['sent_s']-T0)*1000);ack=round((d['ack_s']-T0)*1000)
            slack=(min(n*10,left*1000)+p-ack) if n is not None and left is not None else None
            self.acks.append(dict(id=i,p=p,t=t,send=send,ack=ack,route=d["route"],z=z,base=base,
                                  native=d.get('native'),wire_brightness=d.get('wire_brightness'),prot=prot,
                                  slack=round(slack) if slack is not None else None,cl=d.get("class","unknown")))
        elif kind in ("additional_effect_ack","weak_percussion_ack") and self.acks:
            self.acks[-1]["effect"]=kw.get('effect') or 'weak'
        elif kind in ("spatial_early_plan","spatial_early_shadow"):
            self.shadow.append(dict(event=kind,at_ms=tm,id=i,
                position_s=ctx.get("position_s"),track=ctx.get("track"),**kw))
        elif kind=="spatial_dwell_ack" and self.acks:
            detail=kw.get("spatial",{})
            self.acks[-1]["spatial_dwell"]=detail
            if detail.get("baseline_rgb"):
                self.acks[-1]["base"]=self.intern([[200,detail["baseline_rgb"]]])
        elif kind=="arrangement_ack" and self.acks:
            self.acks[-1]["arrangement"]=kw.get("arrangement",{})
        elif kind=="bass_wave_ack" and self.acks:
            self.acks[-1]["bass_wave"]=kw.get("bass_wave",{})
        elif kind=="quiet_fade_ack" and self.acks:
            self.acks[-1]["quiet_fade"]=dict(rgb=kw.get("digital_rgb"),step=kw.get("relative_step"))
        elif kind=="primary_reaction_ack" and self.acks:
            self.acks[-1]["primary_cue"]=kw.get("instrument_cue",{})
        elif kind=="instrument_reaction_ack" and self.acks:
            base=self.acks[-1].get("effect")
            cue=kw.get("instrument_cue",{})
            self.acks[-1]["instrument_cue"]=cue
            self.acks[-1]["effect"]=(base+"+" if base else "")+"instrument/"+str(cue.get("kind","candidate"))+"/"+str(cue.get("role","unknown"))
    def declared(self,p):
        self.base=self.intern(rle(p))

class Link:
    def __init__(self,c,tr,radio,comparison):self.c=c;self.tr=tr;self.radio=radio;self.comparison=comparison
    def api(self,endpoint,**args):
        if endpoint=="status":
            self.c.advance(.025 if self.radio=="conservative" else .001);return "VIRTUAL-LAB"
        if endpoint=="diy":return True
        if endpoint not in ("diy_fill","diy_upload","scene_effect","color"):raise AssertionError("not a virtual lighting operation")
        actual=len(rle(args['pixels'])) if endpoint=="diy_upload" else 0
        n=len(self.tr.pool[self.tr.base]) if endpoint=="diy_upload" and self.comparison=="fixed" and self.tr.base is not None else actual
        k=route_class(endpoint,n)
        # Upper next-reference cost for unmeasured intermediate bin; explicit simulation, not a measurement.
        cost=NOMINAL[k]
        if self.radio=="conservative":
            cost=round(cost*1.25)+(21000 if (self.c.us//700000)%5==2 else 0)
        if self.radio=="fault" and self.c.us>=8000000:
            self.c.advance(.3);raise OSError("simulated ACK failure")
        self.c.advance(cost/1e6);return True

def effective(settings, mode):
    cfg=dict(settings)
    if mode=="off":cfg.update(catalog_effect="off",room_effects=False,weak_percussion=False,instrument_reaction=False,primary_reaction=False,bass_wave=False,quiet_fade=False,calm_smooth=False,arrangement_6s=False,spatial_dwell=False)
    elif mode=="current":pass
    elif mode in ("room","room-off"):cfg["room_effects"]=mode=="room"
    elif mode in ("weak","weak-off"):cfg["weak_percussion"]=mode=="weak"
    elif mode in ("pitch-on","pitch-off"):cfg["instrument_reaction"]=mode=="pitch-on"
    elif mode in ("primary-on","primary-off"):cfg["primary_reaction"]=mode=="primary-on"
    elif mode in ("spatial-on","spatial-off"):cfg["spatial_dwell"]=mode=="spatial-on"
    elif mode in ("strict-c-on","strict-c-off"):cfg["strict_c_priority"]=mode=="strict-c-on"
    elif mode in ("arrangement-on","arrangement-off"):cfg["arrangement_6s"]=mode=="arrangement-on"
    else:cfg["catalog_effect"]="off" if mode=="catalog-off" else mode
    return cfg

def simulate(req,pilot,total,mode):
    c=Clock(total);stop=Flag(c,True);tr=Trace(c,req['comparison'],req['radio'])
    link=Link(c,tr,req['radio'],req['comparison'])
    track=req['track'];bri=req['brightness'];cfg=effective(req['settings'],mode)|{'pilot':track}
    # Reuse only fresh loaded map state for each variant. Patches are confined to the dedicated worker process.
    with ExitStack() as st:
        patchit=lambda obj,k,v:st.enter_context(patch.object(obj,k,v))
        patchit(engine,'time',SimpleNamespace(monotonic=c.now))
        patchit(engine,'threading',SimpleNamespace(Thread=threading.Thread,Event=lambda:Flag(c),
                                                  Lock=threading.Lock,RLock=threading.RLock))
        patchit(engine.sources,'live_audio',c.source)
        patchit(pilot_sync,'player_time',lambda uid:c.permit*.04)
        patchit(engine,'Pilot',lambda:pilot)
        patchit(engine,'Renderer',lambda:Renderer(SEED))
        patchit(engine,'neural_choices',lambda:((track,),{}))
        for key in ("compose_catalog","compose_room","accent_bulk"):
            orig=getattr(engine,key)
            def wrapped(px,*args,_fn=orig,**k):
                tr.declared(px)
                return _fn(px,*args,**k)
            patchit(engine,key,wrapped)
        if cfg.get("instrument_reaction") or cfg.get("primary_reaction"):
            raw_pitch=engine.accent_instrument_bulk
            def wrapped_pitch(px,*args,**kwargs):
                if tr.base is None:tr.declared(px)
                return raw_pitch(px,*args,**kwargs)
            patchit(engine,"accent_instrument_bulk",wrapped_pitch)
        s=engine.Sync(link,device="VIRTUAL-LAB")
        if cfg.get("strict_c_priority") is True:
            import c_cadence_0220 as strict
            class InlineStrict:
                def submit(self,key,frozen):
                    self.key=key
                    self.fixture=req.get("strict_barrier_fixture") # virtual test only, never accepted by UI request
                    self.value=None if self.fixture in ("pending","unsupported") else strict.protected_barrier(frozen,structural_only=True,edges_only=True)
                def current(self,key):return self.value if key==getattr(self,"key",None) else None
                def status(self,key):
                    if key!=getattr(self,"key",None):return "unavailable"
                    if self.fixture=="pending":return "loading"
                    return "ready" if self.value is not None else "unsupported"
                def close(self):pass
            patchit(strict,"StrictBarrierWorker",InlineStrict)
        if req.get("spatial_shadow") is True:
            import early_spatial_026 as early
            class Inline:
                def submit(self,key,data):self.key=key;self.plan=early.compile_plan(data)
                def current(self,key):return self.plan if key==getattr(self,"key",None) else None
                def close(self):pass
            patchit(early,"PlanWorker",Inline)
            s.inspect_early_slots=True
        if cfg.get("instrument_reaction"):
            from instrument_cues_v2 import CueView
            instrument=CueView()
            s.instrument_cues=SimpleNamespace(available=lambda:[track],prepare=instrument.prepare,ready_plan=instrument.ready_plan)
        if cfg.get("primary_reaction"):
            # A real sidecar is loaded once, before advancing the virtual
            # sender clock. Independent tests exercise the async loader.
            from primary_cues_012 import PrimaryCueView
            uid=pilot.data["id"]
            result=PrimaryCueView().ready_plan(track,uid=uid) if "primary_result" not in req else req["primary_result"]
            def exact(name,seen):return result if (name,seen)==(track,uid) else ("waiting",None)
            s.primary_cues=SimpleNamespace(loader=lambda:SimpleNamespace(observe=exact,current=exact,close=lambda:None))
        if cfg.get("bass_wave") or cfg.get("quiet_fade") or cfg.get("calm_smooth"):
            from envelope_wave_012 import EnvelopeView
            envelope_uid=pilot.data["id"]
            envelope=EnvelopeView().ready_plan(track,uid=envelope_uid)
            def exact_envelope(name,seen):
                return envelope if (name,seen)==(track,envelope_uid) else ("waiting",None)
            s.envelope_cues=SimpleNamespace(loader=lambda:SimpleNamespace(observe=exact_envelope,
                                                                        current=exact_envelope,close=lambda:None))
        if cfg.get("arrangement_6s"):
            from arrangement_013 import ArrangementView
            arrangement_uid=pilot.data["id"]
            arrangement=ArrangementView().ready_plan(track,uid=arrangement_uid) if "arrangement_result" not in req else req["arrangement_result"]
            def exact_layers(name,seen):
                return arrangement if (name,seen)==(track,arrangement_uid) else ("waiting",None)
            s.arrangement_view=SimpleNamespace(loader=lambda:SimpleNamespace(observe=exact_layers,
                                                                        current=exact_layers,close=lambda:None))
        s.telemetry=tr;s.track_smoothness=SimpleNamespace(select=lambda name:None,value=lambda name:req["smoothness"])
        s.room_profile=SimpleNamespace(snapshot=lambda:req.get("room") or {"approximate":True,"boundaries":[47,111],"led_count":200})
        s._last_seen=c.now()+total*.04+500
        s._transport_bench={k:[(c.now(),NOMINAL[l]/1e6,n)]*3 for k,l,n in
             [('fill','fill',1),('zones12','compact',12),('pairs22','pairs22',100),('steps12','steps12',133),('alternate11','alternate11',200)]}
        s.command("settings",bri,options=cfg)
        try:s.run_music(stop)
        except OSError:
            if req["radio"]!="fault" or not tr.failures:raise
    output=dict(pool=tr.pool,acks=tr.acks,failures=tr.failures,intents=tr.intents,reasons=dict(tr.reasons),denied=tr.denied,
                expected=tr.expected,sections=tr.timeline,raw_digest=tr.raw.hexdigest(),frames=len(tr.cues),mode=mode)
    if cfg.get("primary_reaction"):
        status,plan=result
        output.update(primary_blocks={k:v for k,v in tr.primary_trace.summary.items() if k not in ("candidate_windows","ack")},
                      primary_status=status,primary_candidates=[e.public() for e in plan.events] if plan is not None else [])
    if req.get("spatial_shadow") is True:
        observation=tr.snapshot()
        output.update(early_shadow=list(tr.shadow),transport_ack=observation["transport_ack"],ack_spans=observation["ack_spans"])
    if cfg.get("arrangement_6s"):
        arc_status,arc_plan=arrangement
        output.update(arrangement_status=arc_status,arrangement_events=[e.public() for e in arc_plan.events] if arc_plan else [])
    return output
