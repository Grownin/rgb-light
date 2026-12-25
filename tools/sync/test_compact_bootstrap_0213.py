import unittest
from copy import deepcopy
from compact_bootstrap_0213 import parse, BINS
from send_policy import Policy
class Test(unittest.TestCase):
    def setUp(self):
        self.manual={f"bulk:{n}":[{"at":1000.-n-i,"ack_s":.205,"gap_s":None} for i in range(3)] for n in BINS}
        self.hist={"schema":1,"device":"fixture","source":"ordinary-controller-rapid-ack-v1",
         "sha256":"f"*64,"captured_at":1000.,"compact":[[990-i,.242] for i in range(24)],
         "rapid":[[989-i,.097,.001] for i in range(24)]}
    def load(self,**kw):return parse(kw.get("device","fixture"),kw.get("manual",self.manual),kw.get("history",self.hist),12000.,1000.)
    def test_actual_separate_prior(self):
        p=self.load();self.assertIsNotNone(p)
        self.assertLess(p.stamp,12000.)
        self.assertAlmostEqual(p.entry_estimate,.23)
        self.assertGreaterEqual(p.bulk_tail,.30)
        self.assertGreaterEqual(p.restore_tail,.14)
    def test_no_delayed_recovery_or_wrong_device_or_stale(self):
        self.assertIsNone(self.load(device="wrong"))
        x=deepcopy(self.hist);x["rapid"][0][2]=1.25;self.assertIsNone(self.load(history=x))
        x=deepcopy(self.hist);x["rapid"][0][0]=-50000;self.assertIsNone(self.load(history=x))
        y=deepcopy(self.manual);del y["bulk:3"];y["recovery:3"]=deepcopy(self.manual["bulk:3"]);self.assertIsNone(self.load(manual=y))
    def test_slow_or_duplicate_sample_is_not_filtered_away(self):
        y=deepcopy(self.manual);y["bulk:12"].append({"at":999.,"ack_s":.5,"gap_s":None})
        self.assertIsNone(self.load(manual=y))
        x=deepcopy(self.hist);x["rapid"][1]=x["rapid"][0];self.assertIsNone(self.load(history=x))
    def test_independent_reserve_keeps_protected_and_vetoes_tight(self):
        p=Policy();p.lane(1).prior=(990.,.30);p.lane("fill").prior=(990.,.04)
        f={"mapped":True,"direct_fill":True,"kick_age":60,"next_kick":45,"ai_left":1.}
        self.assertEqual(p.deadline(f,1000.,1000.,5),"allow")
        p.compact_bootstrap_restore=(990.,.20)
        self.assertEqual(p.deadline(f,1000.,1000.,5),"bootstrap_window")
        f["next_kick"]=150;f["ai_left"]=2.
        self.assertEqual(p.deadline(f,1000.,1000.,5),"allow")
        self.assertEqual(p.deadline(f|{"lit":True},1000.,1000.,5),"protected")
