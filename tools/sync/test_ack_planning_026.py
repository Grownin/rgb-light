"""No BLE, audio, process launch, or real profile; passive evidence + map timing."""
from types import SimpleNamespace
import unittest

from ack_evidence_026 import AckEvidence,Spans
from early_spatial_026 import Freeze,PlanWorker,Window,compile_plan,freeze,witness
from send_policy import Policy
from telemetry import ObservedProxy,Telemetry

A,B="#010102","#010201"
C,D="#020103","#020301"
UID="a"*64+"-2400"
Q=(A,)*44+(B,)*61+(A,)*95
Q2=(C,)*44+(D,)*61+(C,)*95
RLE=[[44,A],[61,B],[95,A]]
RLE2=[[44,C],[61,D],[95,C]]

class AckTest(unittest.TestCase):
    def observed(self,n=24):
        b=AckEvidence()
        for i in range(n):
            t=i*1.3
            self.assertEqual(b.observe("bulk",3+(i%2),t,t+.21,2)["bucket"],"bulk_1")
            self.assertEqual(b.observe("fill",1,t+.219,t+.31,2)["bucket"],"fill_after_compact")
            b.observe("fill",1,t+.51,t+.55,2)
        return b

    def test_actual_buckets_conditioning_and_age(self):
        b=self.observed()
        t=30.65
        q=b.snapshot(t)
        self.assertEqual(q["phase"],"warm");self.assertEqual(q["buckets"]["fill_after_compact"]["n"],24)
        self.assertEqual(q["buckets"]["fill_regular"]["p50_ms"],40)
        self.assertEqual(q["buckets"]["bulk_1"]["exact_runs"],{"3":12,"4":12})
        self.assertEqual(q["buckets"]["fill_after_compact"]["p50_ms"],91)
        self.assertEqual(q["compact_s"],.28);self.assertEqual(q["recovery_s"],.12)
        self.assertEqual(b.envelope(t+31)["reason"],"stale_recent_lane")
        self.assertEqual(b.snapshot(t+302)["buckets"],{})

    def test_untrusted_samples_cannot_refresh_books(self):
        b=self.observed(23)
        self.assertEqual(b.envelope(29)["phase"],"cold")
        b.observe("bulk",15,30.,30.26,3)
        self.assertEqual(b.observe("fill",1,30.265,30.37,3)["bucket"],"fill_after_large")
        b.observe("bulk",4,31.,31.20,3)
        self.assertEqual(b.observe("fill",1,32.40,32.53,3)["bucket"],"fill_bulk_delayed")
        self.assertEqual(b.envelope(32.53)["restore_n"],23)
        self.assertIsNone(b.observe("fill",1,33.,33.04,3,confirmed=False))
        self.assertEqual(b.snapshot(33.04)["buckets"],{})
        self.assertEqual(b.snapshot(33.04)["unknown_transactions"],1)
        self.assertEqual(b.observe("fill",1,34.,34.04,4)["bucket"],"fill_after_idle")

    def test_less_evidence_never_becomes_a_fast_bound(self):
        b=self.observed()
        b.observe("bulk",3,32.,32.351,2)
        self.assertEqual(b.envelope(32.35)["phase"],"warm") # sample still in flight at this timestamp
        self.assertEqual(b.envelope(32.351)["reason"],"slow_tail")
        b.invalidate();self.assertEqual(b.envelope(33)["phase"],"cold")

    def test_time_weight_wall_ack_stable_geometry_epoch(self):
        b=Spans()
        b.update(1.0,"multi-lit",RLE,3)
        b.update(1.38,"multi-lit",RLE2,3)
        self.assertEqual(b.snapshot(1.60)["completed"]["same_geometry"]["current_ms"],600)
        b.update(1.67,"mono",[[200,C]],3)
        b.update(1.71,"multi-lit",RLE,3)
        b.update(1.92,"multi-lit",RLE,4)
        b.update(2.13)
        vals=b.snapshot(3)["completed"]
        for k in ("multi","same_geometry"):
            self.assertEqual(vals[k]["spans"],3)
            self.assertEqual(vals[k]["total_ms"],1090)
            self.assertEqual(vals[k]["at_least_ms"]["500"],{"dwell_ms":670,"n":1})
            self.assertEqual(vals[k]["at_least_ms"]["800"],{"dwell_ms":0,"n":0})
            self.assertIsNone(vals[k]["current_ms"])

    def test_proxy_passive_zero_extra_commands_and_stale_close(self):
        clock=[100.]
        calls=[]
        def call(endpoint,**values):
            calls.append(endpoint);clock[0]+=.2 if endpoint=="diy_upload" else .04
            return "fictitious OK"
        t=Telemetry(clock=lambda:clock[0]);t.start()
        ctx={"map_epoch":4,"position_s":1.2}
        p=ObservedProxy(SimpleNamespace(api=call),t,ctx,3)
        p.api("diy_upload",pixels=Q)
        self.assertEqual(t.snapshot()["transport_ack"]["buckets"]["bulk_1"]["p50_ms"],200)
        p.api("diy_fill",leds=200,rgb=B[1:],brightness=3)
        self.assertEqual(calls,["diy_upload","diy_fill"])
        self.assertEqual(t.snapshot()["transport_ack"]["buckets"]["fill_after_compact"]["n"],1)
        p.api("diy_upload",pixels=Q2)
        t.event("stale_ack",ctx,reason="unit")
        self.assertIsNone(t.snapshot()["ack_spans"]["completed"]["same_geometry"]["current_ms"])
        t.stop()


class PlanTest(unittest.TestCase):
    def sample(self):
        return Freeze(UID,960,50,((0,600,"verse"),(600,960,"drop")),
                  ((0,610,"waves"),(610,960,"lift")),(90,240,400,600,790),
                  ((90,132),(240,282),(400,442),(600,642),(790,832),(325,350)))
    def test_whole_map_intent_phase_and_protection(self):
        data=self.sample();p=compile_plan(data)
        self.assertTrue(p.windows)
        self.assertEqual(p,compile_plan(data))
        for w in p.windows:
            self.assertEqual(w.section,"verse")
            self.assertLess(w.stop,w.barrier)
            self.assertFalse(any(x<=w.start<y or w.start<x<w.barrier for x,y in data.blocked))
        w=p.windows[0]
        self.assertIs(p.at(w.start,UID,50),w)
        self.assertIsNone(p.at(w.start,"b"*64+"-2400",50))
        self.assertIsNone(p.at(w.start,UID,51))
        self.assertIsNone(p.at(650,UID,50))

    def test_preview_rechecks_intent_identity_and_actual_budget(self):
        w=Window(142,160,240,"verse","layers")
        f={"mapped":True,"direct_fill":True,"kick_age":52,"next_kick":98,"ai_left":1.6,
           "ai_age":2.1,"ai_section":"verse","composition_kind":"layers","advance":0}
        c={"position_s":1.42,"generation_s":10.0,"map_epoch":7}
        p=Policy()
        p.lane(1).observe(10.,.22);p.lane("fill").observe(10.,.09)
        evidence={"phase":"warm","compact_s":.280,"recovery_s":.120}
        self.assertEqual(witness(w,f,c,Q,B,10.02,evidence,p)[0],"eligible")
        self.assertEqual(witness(w,f,c,Q,B,10.02,{"phase":"cold","reason":"sample_count"},p)[0],"cold")
        self.assertEqual(witness(w,f,c,(A,)*200,B,10.02,evidence,p)[0],"intent_not_compact")
        self.assertEqual(witness(w,f|{"drum":True},c,Q,B,10.02,evidence,p)[0],"source")
        self.assertEqual(witness(w,f,c,Q,B,10.15,evidence,p)[0],"stale")
        self.assertEqual(witness(w,f,c|{"position_s":1.66},Q,B,10.02,evidence,p)[0],"stale")
        self.assertEqual(witness(w,f,c,Q,B,10.02,dict(evidence,compact_s=.279),p)[0],"unknown_cost")

    def test_freeze_uses_validated_current_sensitivity_only(self):
        dyn=SimpleNamespace(cuts=[400],bass=[],gradients=[(510,530,5)])
        score=SimpleNamespace(m={"id":UID,"segments":[(0,600,"verse")]},dynamics=dyn,times=[420])
        p=SimpleNamespace(data={"id":UID,"rate":8000,"duration_samples":48000},neural=score,
             reactions=SimpleNamespace(plan=[(0,600,"waves",.2,.3)]),stems=[1],sensitivity=50,ticks=[100,250,450])
        cfg={"mode":"Авто","blink":"Мягкий ритм","color_separation":True,"sensitivity":50,"diversity":65}
        z=freeze(p,cfg)
        self.assertIn((381,516),z.blocked)
        self.assertIsNone(freeze(p,cfg|{"sensitivity":49}))
        self.assertIsNone(freeze(p,cfg|{"color_separation":False}))
        p.data["id"]="a/b"
        self.assertIsNone(freeze(p,cfg))
