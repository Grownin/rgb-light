import unittest
from dataclasses import replace
from effect_candidates_0216 import Candidate,Section
from inplace_draft_0217 import *
A,B="#010102","#010201"
BASE=(A,)*100+(B,)*100
S=Section(0,0.,10.,"verse")
E=Candidate(8,"synthetic",2.,7.,2.,S,(47,153),False,"synthetic")
class TestInplace(unittest.TestCase):
    def test_same_route(self):
        p,why=proposal(E,BASE,BASE);self.assertIsNotNone(p,why)
        self.assertEqual(run_count(p.pixels),2);self.assertEqual(signature(BASE),signature(p.pixels))
        self.assertEqual(model_bytes(BASE),model_bytes(p.pixels));self.assertNotEqual(p.original_sha,p.proposed_sha)
        self.assertFalse(p.optical_authority);self.assertTrue(p.virtual_only)
    def test_wrong_count(self):self.assertIsNone(proposal(replace(E,geometry=(47,64,89)),BASE,BASE)[0])
    def test_wrong_intent(self):self.assertIsNone(proposal(E,BASE,(A,)*200)[0])
    def test_wrong_mask(self):self.assertIsNone(proposal(E,(A,)*100+("#000000",)*100,BASE)[0])
    def test_wrong_budget(self):self.assertIsNone(proposal(E,(A,)*100+("#010202",)*100,BASE)[0])
    def test_no_change(self):
        self.assertIsNone(proposal(replace(E,geometry=(100,100)),BASE,BASE)[0])
    def test_short_segments(self):self.assertIsNone(proposal(replace(E,geometry=(3,197)),BASE,BASE)[0])
    def test_bytes_exact(self):
        p=(A,)*47+(B,)*153
        self.assertEqual(model_bytes(BASE),model_bytes(p))
        self.assertNotEqual(model_bytes(BASE),model_bytes((A,)*40+(B,)*30+(A,)*130))
    def test_rle_invalid(self):
        self.assertEqual(expand([(201,A)]),());self.assertEqual(expand([(100,A),(100,B)]),BASE)
if __name__=="__main__":unittest.main()
