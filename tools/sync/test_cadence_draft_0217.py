"""Synthetic non-hardware proof, not a saved controller profile."""
import unittest
from dataclasses import replace
from cadence_draft_0217 import *
H='a'*64
P=Profile("synthetic","nominal",H,H,H,6000000)
BASE=Baseline(P,(Call(0,43000,"diy_fill",H,("010102",3,200)),
                 Call(2000000,2150000,"scene_effect",H),
                 Call(3000000,3050000,"diy_fill",H,("010102",3,200)),
                 Call(5500000,5550000,"diy_fill",H,("020101",3,200))),H,H,H)
def fit(b=BASE,p=P,**kw):
    opts=dict(event_id="synthetic",position_ms=100,entry_send=100000,
              score_deadline=2000000,runs=2,output_sha=H,validated=True)
    return candidate_fit(b,p,**(opts|kw))
class TestCadence(unittest.TestCase):
    def test_positive(self):
        r=fit();self.assertIsNotNone(r);self.assertEqual(r.return_send-r.entry_ack,500000)
        proof=replay(BASE,P,(r,));self.assertTrue(proof["exact_all_baseline_calls"])
        self.assertFalse(proof["live_cadence_witness"]);self.assertEqual(proof["insertions"],1)
    def test_both_profiles(self):
        p=replace(P,radio="conservative");b=replace(BASE,profile=p)
        self.assertIsNotNone(fit(b,p));self.assertTrue(replay(b,p,(fit(b,p),))["exact_all_baseline_calls"])
    def test_mismatch(self):
        self.assertIsNone(fit(BASE,replace(P,config_sha='b'*64)))
        self.assertIsNone(fit(BASE,replace(P,virtual_only=False)))
    def test_native_protected(self):
        self.assertIsNone(fit(entry_send=1500000))
        self.assertIsNone(fit(entry_send=2200000,score_deadline=5000000))
    def test_exact_runs(self):
        self.assertIsNone(fit(runs=4));self.assertIsNone(fit(validated=False))
    def test_no_lease_after_last_call(self):
        self.assertIsNone(fit(entry_send=5600000,score_deadline=7000000))
    def test_foreign_or_forged(self):
        r=fit();self.assertIsNone(replay(BASE,P,(replace(r,restore_sha="f"*64),)))
        self.assertIsNone(replay(BASE,P,(replace(r,return_ack=r.return_ack+1),)))
    def test_overlap(self):
        r=fit();s=fit(entry_send=200000);self.assertIsNotNone(s)
        self.assertIsNone(replay(BASE,P,(r,s)))
    def test_status_in_gap(self):
        b=replace(BASE,calls=(BASE.calls[0],Call(200000,201000,"status",H),*BASE.calls[1:]))
        self.assertIsNone(fit(b,P))
    def test_invalid_timeline(self):
        b=replace(BASE,calls=(BASE.calls[0],Call(20000,30000,"diy_fill",H)))
        self.assertIsNone(fit(b,P))
if __name__=="__main__":unittest.main()
