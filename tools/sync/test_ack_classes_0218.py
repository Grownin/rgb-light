from unittest import TestCase
from ack_classes_0218 import AckClasses,MAX_ROWS
from telemetry import Telemetry
D="a"*64;L="00000001-0000000000000001-0000000000000001";L2=L[:-1]+"2"
U="b"*64+"-12345"
CTX={"track":"C · AI · test","map_uid":U,"map_epoch":1,"cues":{"mapped":True},"sync_generation":1,"sync_anchor_uid":U}
def receipt(before,after,link=L,generation=1,device=D):
    return dict(device=device,link=link,generation=generation,before=before,after=after)
class Stats(TestCase):
    def setUp(self):
        self.s=AckClasses();self.clock=0.;self.seq=0
    def send(self,route,runs,cost=.04,*,ctx=CTX,confirmed=True,link=L,generation=1,gap=.003,receipt_override=None):
        self.clock+=gap;end=self.clock+cost
        r=receipt(self.seq,self.seq+1,link,generation) if receipt_override is None else receipt_override
        self.s.observe(ctx,route,runs,3,self.clock,end,"session",r,confirmed=confirmed)
        self.clock=end;self.seq+=1
    def stats(self):return self.s.snapshot(self.clock)
    def test_exact_and_grouped_return_and_p95_nearest_rank(self):
        self.send("fill",1)
        for i in range(24):
            self.send("bulk",3,cost=.030+i*.001)
            self.send("fill",1,cost=.020+i*.001)
        x=self.stats()
        self.assertFalse(x["authority"])
        self.assertEqual(x["exact_runs"]["entry"]["3"]["n"],24)
        self.assertAlmostEqual(x["exact_runs"]["entry"]["3"]["p95_ms"],52.)
        self.assertEqual(x["exact_runs"]["entry"]["3"]["max_guard_ms"],53.)
        row=x["grouped_runs"]["return"]["2–3"]
        self.assertEqual(row["n"],24);self.assertEqual(row["p95_ms"],42.);self.assertEqual(row["max_guard_ms"],43.)
        for n,group in ((2,"2–3"),(8,"4–8"),(14,"9–14"),(28,"15–28"),(29,">28"),(200,">28")):
            self.send("bulk",n);self.send("fill",1)
            self.assertIn(str(n),self.stats()["exact_runs"]["entry"])
            self.assertIn(group,self.stats()["grouped_runs"]["entry"])
        self.send("fill",1)
        self.assertEqual(self.stats()["exact_runs"]["direct"]["1"]["n"],1)
        self.assertIsNone(self.stats()["exact_runs"]["direct"]["1"]["p95_ms"])
    def test_link_epoch_gap_and_duplicate(self):
        self.send("bulk",8)
        self.send("fill",1,ctx=CTX|{"map_epoch":2})
        self.assertNotIn("return",self.stats()["exact_runs"])
        self.send("bulk",8,ctx=CTX|{"map_epoch":2})
        self.send("fill",1,link=L2)
        self.assertEqual(set(self.stats()["exact_runs"]),{"fill"})
        self.send("bulk",4,link=L2)
        self.send("fill",1,link=L2,receipt_override=receipt(self.seq-1,self.seq,L2))
        self.assertNotIn("return",self.stats()["exact_runs"])
        self.send("fill",1,link=L2)
        self.assertNotIn("direct",self.stats()["exact_runs"]) # discontinuity
        self.send("bulk",4,link=L2)
        self.send("fill",1,link=L2,generation=2)
        self.assertEqual(set(self.stats()["exact_runs"]),{"fill"})
    def test_failure_unknown_and_expiry(self):
        self.send("fill",1);self.send("bulk",3)
        self.send("fill",1,confirmed=False)
        self.assertEqual(self.stats()["exact_runs"],{})
        self.send("fill",1,receipt_override=receipt(1,2))
        self.assertEqual(self.stats()["exact_runs"],{})
        self.send("fill",1)
        self.assertEqual(set(self.stats()["exact_runs"]),{"fill"})
        self.assertEqual(self.s.snapshot(self.clock+301)["exact_runs"],{})
        self.send("fill",1,ctx=CTX|{"map_uid":"wrong"})
        self.send("bulk",3)
        self.assertNotIn("entry",self.stats()["exact_runs"])
    def test_bound_and_session_reset(self):
        for _ in range(MAX_ROWS+7):self.send("fill",1)
        self.assertLessEqual(len(self.s.rows),MAX_ROWS)
        self.s.observe(CTX,"fill",1,3,self.clock+.01,self.clock+.05,"next",receipt(0,1),confirmed=True)
        self.clock+=.05
        self.assertEqual(self.stats()["exact_runs"]["fill"]["1"]["n"],1)
    def test_telemetry_no_extra_io_no_authority(self):
        t=Telemetry(clock=lambda:self.clock);t.start()
        p=("#000102",)*200
        t.ack(CTX,"fill",p,3,0.,at=.04,receipt=receipt(0,1),transport_ok=True)
        self.clock=.04
        self.assertEqual(t.snapshot()["transport_ack_classes"]["exact_runs"]["fill"]["1"]["n"],1)
        t.failed(CTX,"bulk",.04)
        self.assertEqual(t.snapshot()["transport_ack_classes"]["exact_runs"],{})
        self.assertIsNone(t.passive_timing)
        t.stop()
