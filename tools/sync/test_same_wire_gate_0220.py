import unittest
from dataclasses import replace
from effect_candidates_0216 import Candidate,Section,EffectPlan
from same_wire_gate_0220 import *
A,B="#010102","#010201";P=(A,)*47+(B,)*64+(A,)*89
UID="a"*64+"-123";T="C · AI · synthetic";S="b"*64
E=Candidate(8,"e",2.,7.,2.,Section(0,0.,10.,"verse"),(47,64,89),True,"synthetic")
PLAN=EffectPlan(T,UID,10.,(E,),(2.,))
F=FrameIdentity(T,UID,1,S,3,10,3.,100.)
X={"mapped":True,"direct_fill":True,"ai_section":"verse","kick_age":100,"next_kick":400,"ai_age":3.,"ai_left":7.,"advance":0}
APP=Approval(F,"arrangement",digest(P),"bulk",True,True,.50,100.71,100.01,100.21,True,True,True)
class TestGate(unittest.TestCase):
    def go(self,plan=PLAN,g=F,c=F,f=X,p=P,a=APP,opt_in=True):
        return gate(plan,g,c,f,p,a,opt_in=opt_in,enabled=(8,))
    def test_positive(self):
        v,why=self.go();self.assertIsNotNone(v,why)
        self.assertEqual(v.extra_sends,0);self.assertFalse(v.optical_authority)
        self.assertEqual(tuple(n for n,_ in rle(v.pixels)),(47,64,89));self.assertEqual(budgets(P),budgets(v.pixels))
    def test_default_disabled(self):self.assertIsNone(gate(PLAN,F,F,X,P,APP,enabled=(8,))[0])
    def test_stale(self):
        self.assertIsNone(self.go(c=replace(F,epoch=2))[0]);self.assertIsNone(self.go(c=replace(F,settings_sha="c"*64))[0])
        self.assertIsNone(self.go(c=replace(F,uid="d"*64+"-123"))[0])
    def test_old_approval(self):
        self.assertIsNone(self.go(a=replace(APP,already_approved=False))[0]);self.assertIsNone(self.go(a=replace(APP,original_optional=False))[0])
        self.assertIsNone(self.go(a=replace(APP,route="fill"))[0]);self.assertIsNone(self.go(a=replace(APP,no_active_spatial_lease=False))[0])
    def test_protected(self):
        self.assertIsNone(self.go(f=X|{"drum":True})[0]);self.assertIsNone(self.go(f=X|{"ai_downbeat":True})[0])
        self.assertIsNone(self.go(f=X|{"native_gradient":True})[0])
    def test_hold(self):
        self.assertIsNone(self.go(a=replace(APP,original_hold_lower_s=.10,original_next_dispatch_s=100.31))[0])
        self.assertIsNone(self.go(a=replace(APP,original_next_dispatch_s=101.0))[0])
        self.assertIsNone(self.go(f=X|{"next_kick":55})[0])
    def test_payload(self):
        self.assertIsNone(self.go(p=(B,)*47+(A,)*64+(B,)*89)[0])
if __name__=="__main__":unittest.main()
