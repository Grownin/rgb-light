"""Real sender + fake player observations + fake radio; no live audio or D-Bus."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import threading
import time

import engine
from music_follow import AUTO
from sync_position import Anchor

TRACK="C · AI · Fixture"
UID="a"*64+"-480000"
IDENTITY=(":1.42","/org/mpris/MediaPlayer2/Track/42",UID)

class SenderGate(TestCase):
    def trace(self,*,scheduler,pause_on_status=False,pause_during_ack=False,drop_on_status=False):
        done=threading.Event();link_check=threading.Event();audio_lost=threading.Event()
        events=[];wire=[]
        class Meter(engine.Telemetry):
            def event(self,kind,ctx=None,**fields):
                super().event(kind,ctx,**fields)
                if kind in ("ack","skip","stale_ack"):
                    events.append((kind,dict(ctx or {})|fields))
                    if drop_on_status and kind=="skip" and fields.get("reason")=="unmapped":
                        audio_lost.set()
                    else:done.set()
        class Analyzer:
            def process(self,b,s):return dict(bands=[0],flux=0,envelope=0,melody_onset=False)
        class Pilot:
            name=TRACK;tracker=neural=True;data={"id":UID}
            def apply(self,b,f,cfg,*args,anchor=None,anchor_now=None):
                assert anchor is not None and anchor.usable(anchor_now)
                if b[0]==2:
                    f["sync_lock"]={"state":"hold","reason":"quiet","anchor_epoch":anchor.epoch}
                    return
                f.update(mapped=True,position=1.,kick_age=100,next_kick=400,ai_left=5.,ai_age=5.,
                         ai_section="bridge",direct_fill=True,pilot_status="",composition_kind="riff",
                         ai_expressive=True,sync_lock={"state":"locked","reason":"fixture","anchor_epoch":anchor.epoch})
            def paint(self,frame,*args):return frame
        class Renderer:
            rhythm=SimpleNamespace(info={"hit":0})
            def render(self,f,*args):return [(0.,.1,.65)]*12,"fixture"
        class Follow:
            def __init__(self):
                self.stop=threading.Event()
                self.view=(Pilot(),TRACK,Anchor(1,IDENTITY,"Playing",1.,60.,time.monotonic(),"update"))
            def pause(self):
                self.view=(None,"Pause",Anchor(2,IDENTITY,"Paused",1.,60.,time.monotonic(),"paused"))
        readers=[]
        def make_follow():
            obj=Follow();readers.append(obj);return obj
        class Link:
            def api(self,route,**kw):
                if route=="status":
                    if pause_on_status:readers[0].pause()
                    if drop_on_status:
                        link_check.set()
                        if not audio_lost.wait(2):raise AssertionError("second PCM block did not lose lock")
                    return "test"
                if route not in ("diy","diy_fill","diy_upload"):raise AssertionError(route)
                wire.append((route,kw))
                if route in ("diy_fill","diy_upload") and pause_during_ack:readers[0].pause()
                return True
        def stream(stop):
            yield [1]*320
            if drop_on_status:
                if not link_check.wait(2):raise AssertionError("no final radio status check")
                yield [2]*320
            if not done.wait(2):raise AssertionError("sender never reached decision")
        with ExitStack() as stack:
            for obj,key,value in ((engine,"FollowAnchored",make_follow),(engine,"Pilot",Pilot),
                (engine,"Analyzer",Analyzer),(engine,"Renderer",Renderer),
                (engine,"neural_choices",lambda:([AUTO,TRACK],{})),(engine.sources,"live_audio",stream)):
                stack.enter_context(patch.object(obj,key,value))
            s=engine.Sync(Link(),device="test");s.telemetry=Meter(path=None)
            s.command("settings",3,options={"pilot":AUTO,"scheduler_v2":scheduler,"sync_lock_v2":True,
                "weak_percussion":False,"room_effects":False,"catalog_effect":"off"})
            s.run_music(threading.Event())
        return wire,events,s.state()

    def test_pause_at_final_link_check_denies_old_payload_even_without_scheduler(self):
        for enabled in (True,False):
            wire,events,_=self.trace(scheduler=enabled,pause_on_status=True)
            self.assertEqual(wire,[])
            self.assertTrue(any(k=="skip" and d["reason"]=="stale_player_anchor" for k,d in events))

    def test_ack_that_finishes_after_pause_is_not_visible_as_current_frame(self):
        for enabled in (True,False):
            wire,events,state=self.trace(scheduler=enabled,pause_during_ack=True)
            self.assertEqual(sum(route in ("diy_fill","diy_upload") for route,_ in wire),1)
            self.assertTrue(any(k=="stale_ack" and d["reason"]=="stale_player_anchor" for k,d in events))
            self.assertEqual(state["zones"],[])

    def test_audio_loss_same_player_epoch_denies_old_payload(self):
        wire,events,_=self.trace(scheduler=False,drop_on_status=True)
        self.assertEqual(wire,[])
        self.assertTrue(any(k=="skip" and d["reason"]=="unmapped" for k,d in events))
        self.assertTrue(any(k=="skip" and d["reason"]=="stale_player_anchor" for k,d in events))
