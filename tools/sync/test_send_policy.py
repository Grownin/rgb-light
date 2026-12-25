"""Pure helpers and isolated Sync sender. No real map/player/device/audio/profile accesses."""
import threading
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import engine
from music_visuals import DEFAULTS,settings
from send_policy import Epoch,Policy,fill_key,bulk_key,packet_bin,mandatory


class Decisions(unittest.TestCase):
    def test_strict_optin(self):
        self.assertIs(DEFAULTS["scheduler_v2"],True)
        self.assertIs(settings({"scheduler_v2":True})["scheduler_v2"],True)
        for v in (1,"true",None):
            with self.assertRaises(ValueError):settings({"scheduler_v2":v})
    def test_epoch(self):
        e=Epoch();e.source("X");a=e.observe(True,10,1)
        self.assertEqual(e.observe(True,10.04,1.04),a)
        self.assertEqual(e.observe(True,12,3),a) # wall-clock gap, no synthetic seek
        for pos,at in ((5,3.04),(30,3.08)):
            b=e.observe(True,pos,at);self.assertGreater(b,a);a=b
        a=e.observe(False,None,3.12);self.assertFalse(e.valid(a))
        self.assertEqual(a,e.observe(False,None,3.16))
        b=e.observe(True,30.04,3.20);self.assertGreater(b,a)
        e.source("Y");self.assertFalse(e.valid(b))
    def test_conditional_dedup(self):
        p=Policy();f=fill_key("#000201",3)
        p.ack(3,bulk_key(["#000201","#010101"]))
        for _ in range(10):self.assertFalse(p.restore(3,f,{}))
        self.assertTrue(p.restore(3,f,{"impact":True}))
        p.ack(3,f)
        self.assertFalse(p.restore(3,f,{"impact":True}))
        self.assertTrue(p.restore(3,fill_key("#000201",2),{}))
        self.assertTrue(p.restore(4,f,{}))
        self.assertFalse(p.exact(3,bulk_key(["#000201"])))
    def test_absolute_deadline_and_route(self):
        p=Policy();p.lane(1).observe(2,.20);p.lane("fill").observe(2,.04)
        f=dict(mapped=True,next_kick=40,kick_age=81,ai_left=1.)
        self.assertEqual(p.deadline(f,2,2.01,12),"allow")
        self.assertEqual(p.deadline(f,2,2.13,12),"deadline") # delayed status
        self.assertEqual(p.deadline(f|{"ai_left":.20},2,2.01,12),"deadline")
        self.assertEqual(p.deadline(f|{"drum":True},2,2.01,12),"protected")
        self.assertEqual(p.deadline(f|{"ai_gap":0},2,2.01,12),"protected")
        self.assertEqual(p.deadline(f|{"ai_left":float("nan")},2,2.01,12),"unknown_deadline")
        self.assertEqual(p.deadline(f,2,2.01,134),"unknown_cost")
        self.assertEqual(packet_bin(133),packet_bin(134))
    def test_backoff_requires_fresh_ordinary_acks(self):
        p=Policy();q=p.lane(1);q.observe(0,.20);q.backoff(1)
        self.assertEqual(q.until,6)
        for t in (2,3,4):q.observe(t,.205)
        for t in (6,7,8):q.observe(t,.20,ordinary=False)
        self.assertIsNone(q.budget(9))
        for t in (10,11,12):q.observe(t,.21)
        self.assertEqual(q.budget(12),.21)
        q.backoff(13);self.assertEqual(q.until,28)
        q.backoff(14);self.assertEqual(q.until,74)
        self.assertIsNone(q.budget(300))
    def test_fresh_uses_worst_not_best(self):
        p=Policy();q=p.lane(1);q.prior=(0,.20)
        self.assertAlmostEqual(q.budget(400),.22)
        q.observe(410,.22);q.observe(411,.204)
        self.assertAlmostEqual(q.budget(412),.22)


class MockSender(unittest.TestCase):
    def scenario(self, trigger, action, *, enabled=True):
        old,new="C old","C new"
        entered=threading.Event();new_queued=threading.Event();done=threading.Event()
        wires=[];skips=[];acks=[]
        class Analyzer:
            def process(self,block,sens):
                return dict(bands=[0,0,0],flux=0,envelope=0,hit=0)
        class Pilot:
            name=old;tracker=True;neural=True
            def select(self,name):self.name=name
            def apply(self,block,f,*args):
                if block is not None:
                    f.update(mapped=True,position=block,direct_fill=True,kick_age=60,next_kick=200,
                             ai_section="verse",pilot_status="",hit=0)
            def paint(self,frame,*args):return frame
        class Renderer:
            rhythm=SimpleNamespace(info={})
            def render(self,f,*args):return [(0.,.3,.6)]*12,"x"
        class Link:
            def api(self,endpoint,**kw):
                if endpoint==trigger and not entered.is_set():
                    entered.set()
                    if not new_queued.wait(2.):raise AssertionError("Producer did not advance during mock transaction")
                if endpoint=="status":return "test"
                if endpoint=="diy":return True
                if endpoint=="diy_fill":wires.append((endpoint,kw));return True
                raise AssertionError(endpoint)
        class Meter(engine.Telemetry):
            def event(self,kind,ctx=None,**fields):
                super().event(kind,ctx,**fields)
                c=ctx or {}
                if kind=="queued" and (c.get("track")==new or c.get("position_s")==20.):new_queued.set()
                if kind=="skip":
                    skips.append(fields.get("reason"))
                    if fields.get("reason")=="unmapped":new_queued.set()
                    if fields.get("reason")=="stale_epoch_or_setting" and action=='loss':done.set()
                if kind=="ack":
                    acks.append((c.get("track"),c.get("position_s"),c.get("map_epoch")))
                    if c.get("track")==new or c.get("position_s")==20.:done.set()
        with ExitStack() as stack:
            def mock(obj,key,val):stack.enter_context(patch.object(obj,key,val))
            mock(engine,"Analyzer",Analyzer);mock(engine,"Pilot",Pilot);mock(engine,"Renderer",Renderer)
            mock(engine,"neural_choices",lambda:([old,new],{}))
            sync=engine.Sync(Link(),device="test")
            sync.telemetry=Meter(path=None)
            sync.command("settings",3,options=dict(pilot=old,color_separation=False,scheduler_v2=enabled))
            def stream(stop):
                yield 1.
                if not entered.wait(2.):raise AssertionError("Sender did not enter mocked link")
                if action=="switch":
                    sync.command("settings",3,options={"pilot":new})
                    yield 2.
                elif action=="seek":yield 20.
                elif action=="brightness":
                    sync.command("brightness",2)
                    yield 20.
                else:yield None
                if not done.wait(2.):raise AssertionError("Expected current map outcome")
            mock(engine.sources,"live_audio",stream)
            sync.run_music(threading.Event())
        return acks,wires,skips
    def test_change_during_status_stale_never_sent(self):
        a,w,s=self.scenario("status","switch")
        self.assertEqual([x[:2] for x in a],[("C new",2.)]);self.assertEqual(len(w),1)
        self.assertIn("stale_epoch_or_setting",s)
    def test_seek_during_status(self):
        a,w,s=self.scenario("status","seek")
        self.assertEqual([x[:2] for x in a],[("C old",20.)]);self.assertEqual(len(w),1)
    def test_lost_map_during_status_no_write(self):
        a,w,s=self.scenario("status","loss")
        self.assertEqual(a,[]);self.assertEqual(w,[]);self.assertIn("unmapped",s)
    def test_brightness_change_during_status(self):
        a,w,s=self.scenario("status","brightness")
        self.assertEqual(len(w),1);self.assertEqual(w[0][1]["brightness"],2)
        self.assertEqual([x[1] for x in a],[20.]);self.assertIn("stale_epoch_or_setting",s)
    def test_old_in_flight_ack_not_new_map_baseline(self):
        a,w,s=self.scenario("diy_fill","switch")
        self.assertEqual([x[:2] for x in a],[("C old",1.),("C new",2.)])
        self.assertNotEqual(a[0][2],a[1][2]);self.assertEqual(len(w),2);self.assertEqual(w[0],w[1])


class DecoratedSender(unittest.TestCase):
    def run_trace(self, *, slow=False):
        import time
        track="C test"
        positions=(1.,1.04,1.08,1.12,1.16)
        observed={p:threading.Event() for p in positions}
        trace=[];status_calls=0
        class Meter(engine.Telemetry):
            def event(self,kind,ctx=None,**fields):
                super().event(kind,ctx,**fields)
                p=(ctx or {}).get("position_s")
                if kind in ("ack","skip","scheduler_veto") and p in observed:
                    trace.append((kind,p,fields.get("reason"),(ctx or {}).get("route")))
                    if kind in ("ack","skip"): observed[p].set()
        class Analyzer:
            def process(self,b,s): return dict(bands=[0],flux=0,envelope=0)
        class Pilot:
            name=track;tracker=neural=True
            def apply(self,b,f,*args):
                f.update(mapped=True,position=b,kick_age=80,next_kick=50 if slow else 200,
                         ai_section="verse",ai_left=4,direct_fill=True,pilot_status="",tone_band=2,
                         ai_expressive=True,drum=b in positions[3:],lit=b in positions[3:])
            def paint(self,frame,*args): return frame
        class Renderer:
            rhythm=SimpleNamespace(info={"hit":0})
            def render(self,f,*args):return [(0.,.1,.5) if f['position']==1. else (0.,.3,.7)]*12,"x"
        class Link:
            def api(self,route,**kw):
                nonlocal status_calls
                if route=="status":
                    status_calls+=1
                    if slow and status_calls==2: time.sleep(.39)
                    return "dev"
                if route not in ("diy","diy_fill","diy_upload"): raise AssertionError(route)
                return True
        def stream(stop):
            for p in positions:
                yield p
                if not observed[p].wait(2.):raise AssertionError(f"missing completion: {p} {trace}")
        with ExitStack() as stack:
            def mock(obj,key,val):stack.enter_context(patch.object(obj,key,val))
            mock(engine,"Analyzer",Analyzer);mock(engine,"Pilot",Pilot);mock(engine,"Renderer",Renderer)
            mock(engine,"neural_choices",lambda:([track],{}));mock(engine.sources,"live_audio",stream)
            mock(engine,"quiet_bulk_slot",lambda f,t,age,previous,elapsed:previous)
            def two(px,f,allow_uniform=False):
                if not allow_uniform:return None
                return tuple(px[:100]+["#020201"]*100)
            mock(engine,"tone_zones",two)
            sync=engine.Sync(Link(),device="dev");sync.telemetry=Meter(path=None)
            sync.command("settings",3,options={"pilot":track,"scheduler_v2":True})
            at=time.monotonic()
            sync._transport_bench={"fill":[(at,.04,1)]*3,"zones12":[(at,.206,12)]*3}
            sync.run_music(threading.Event())
        return trace
    def test_protected_restore_but_no_forced_mono_between_cues(self):
        t=self.run_trace()
        self.assertEqual([(x[1],x[3]) for x in t if x[0]=="ack"],[(1.,"fill"),(1.04,"bulk"),(1.12,"fill")])
        self.assertIn(("skip",1.08,"dedup",None),t)
        self.assertIn(("skip",1.16,"dedup",None),t)
    def test_delayed_link_check_falls_back_to_original_fill(self):
        t=self.run_trace(slow=True)
        self.assertIn(("scheduler_veto",1.04,"deadline",None),t)
        self.assertEqual([(x[1],x[3]) for x in t if x[0]=="ack"],[(1.,"fill"),(1.04,"fill")])
