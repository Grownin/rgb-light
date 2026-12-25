import unittest
from dataclasses import replace
from same_wire_runtime_0220 import *
from effect_candidates_0216 import Candidate,Section,EffectPlan
A,B="#010102","#010201";P=(A,)*47+(B,)*64+(A,)*89
UID="a"*64+"-123";T="C · AI · synthetic";S="b"*64
E=Candidate(8,"e",2.,7.,2.,Section(0,0.,10.,"verse"),(47,64,89),True,"synthetic")
PLAN=EffectPlan(T,UID,10.,(E,),(2.,))
F=FrameIdentity(T,UID,1,S,3,10,3.,100.)
X={"mapped":True,"direct_fill":True,"ai_section":"verse","kick_age":100,"next_kick":400,"ai_age":3.,"ai_left":7.,"advance":0}
class TestRuntime(unittest.TestCase):
    def test_prediction(self):
        p,why=predict(PLAN,F,X,P,family="arrangement",lane_budget=.21,now=100.01)
        self.assertIsNotNone(p,why);self.assertAlmostEqual(p.predicted_overlap_s,.5);self.assertFalse(p.adaptation.optical_authority)
    def test_unknown_timing(self):
        self.assertIsNone(predict(PLAN,F,X,P,family="arrangement",lane_budget=None,now=100.01)[0])
    def test_protected_short(self):
        self.assertIsNone(predict(PLAN,F,X|{"drum":True},P,family="arrangement",lane_budget=.21,now=100.01)[0])
        self.assertIsNone(predict(PLAN,F,X|{"next_kick":45},P,family="arrangement",lane_budget=.21,now=100.01)[0])
    def test_no_repeat(self):
        self.assertIsNone(predict(PLAN,F,X,P,family="arrangement",lane_budget=.21,now=100.01,used={"e"})[0])
    def test_short_actual_logged(self):
        class M:
            def __init__(self):self.events=[]
            def event(self,k,ctx,**f):self.events.append((k,f))
        class Loader:
            def current(self,*_):return ("ready",PLAN)
        m=M();rt=Runtime(m,Loader())
        p,_=rt.propose(F,X,P,family="arrangement",lane_budget=.21,now=100.01)
        rt.record_applied({},p,100.22,True);rt.observe_next_send(100.40)
        self.assertEqual(m.events[-1][0],"same_wire_creative_hold");self.assertTrue(m.events[-1][1]["short"])
        self.assertIsNone(rt.propose(F,X,P,family="arrangement",lane_budget=.21,now=100.05)[0])
if __name__=="__main__":unittest.main()
