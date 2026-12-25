import unittest
from itertools import groupby
from types import SimpleNamespace as Obj
from random import Random
from catalog_effects import CatalogPlan,compose_catalog,MODES,OBSERVED

B,T=OBSERVED
N="#000000"
SAMPLES=dict(riff=3,bar=5,wall=1,duet=1,memory=1,scale=3,lock=2,hinge=0,reply=1,strata=(0,2,1))
def ready():return dict(mapped=True,direct_fill=True,kick_age=200,next_kick=200,
                        ai_section="verse",catalog_cue=dict(SAMPLES))
def draw(p,f,key):return compose_catalog(p,f,key,spatial_approved=True,protected=False)
def runs(p):return sum(1 for _ in groupby(p))
def sample():return tuple(OBSERVED[(j//5)%2] if j//5%8!=7 else N for j in range(200))

class Plan(unittest.TestCase):
    def fixture(self,*,segments=None):
        score=Obj(m=dict(segments=segments or [[0,1000,"verse"],[1000,2000,"chorus"]]),
                  downbeats=list(range(0,2001,200)),
                  kicks=[(t,235,0) for t in range(0,2000,100)]+[(50,182,0)])
        rows=[[0,120,45,130,120 if (t*2)%200<50 else 5,5,0] for t in range(1000)]
        lv=[(.65,.55,.30,.46) if i<12 else (.20,.55,.18,.57) for i in range(40)]
        l=Obj(levels=lv,blocks=[[True]*4 for _ in lv],spectrum=[(.20 if i<10 else .70,.4,.3,.24) for i in range(20)],
              cues=[Obj(tick=0,role='bass',kind='entry'),Obj(tick=150,role='voice',kind='entry'),Obj(tick=400,role='other',kind='entry')])
        return score,rows,l
    def test_real_grid_no_unconfirmed_kick(self):
        score,rows,l=self.fixture();p=CatalogPlan(score,rows,l)
        self.assertNotIn('bar',p.at(195));self.assertEqual(p.at(205)['bar'],5)
        # Adding a mix-only low-ranked kick at 50 cs cannot populate the second bin.
        score.kicks=[(t,182,0) for t in range(0,2000,50)]
        q=CatalogPlan(score,rows,l);self.assertNotIn("bar",q.at(300));self.assertNotIn("lock",q.at(800))
    def test_repeat_bass_not_inferred_from_kit(self):
        score,rows,l=self.fixture()
        self.assertNotIn('riff',CatalogPlan(score,rows,l).at(20))
        self.assertEqual(CatalogPlan(score,rows,l).at(245)['riff'],1)
        for row in rows:row[4]=0
        self.assertNotIn('riff',CatalogPlan(score,rows,l).at(245))
    def test_supports_distinct_semantic_directions(self):
        score,rows,l=self.fixture();a=CatalogPlan(score,rows,l)
        self.assertIn("duet",a.at(500));self.assertIn("wall",a.at(500));self.assertIn("scale",a.at(500))
        self.assertEqual(a.at(500)["strata"],(1,0,3))
        self.assertNotIn("lock",a.at(200));self.assertIn("lock",a.at(450))
        self.assertNotIn("reply",a.at(550));self.assertEqual(a.at(700)["reply"],1)
        self.assertNotIn("memory",a.at(800));self.assertEqual(a.at(1150)["memory"],1)
        self.assertIn("hinge",a.at(500))
        l.spectrum=[(.20,.4,.3,None)]*20
        b=CatalogPlan(score,rows,l);self.assertNotIn("hinge",b.at(500));self.assertNotIn("memory",b.at(1150))
    def test_fail_closed_seek_and_bounds(self):
        score,rows,l=self.fixture(segments=[[0,622,"verse"],[716,2000,"chorus"]])
        a=CatalogPlan(score,rows,l);self.assertEqual(a.at(690),{})
        # No half-second entry-effects spill into the next annotated segment.
        self.assertNotIn("duet",a.at(718))
        for t in (-1,True,2000,2001,None,15.):self.assertEqual(a.at(t),{})
        v=a.at(500);rr=a.at(500);v['x']=1;a.at(1500);self.assertEqual(a.at(500),rr)
        bare=CatalogPlan(score,None,None);self.assertIn("bar",bare.at(405));self.assertNotIn("duet",bare.at(405))
        self.assertEqual(CatalogPlan().at(0),{})
    def test_no_grid_no_bar(self):
        score,rows,l=self.fixture();score.downbeats=[]
        p=CatalogPlan(score,rows,l);self.assertNotIn("bar",p.at(500));self.assertNotIn("riff",p.at(500))

class Render(unittest.TestCase):
    def test_all_10_distinct_optics_not_asserted(self):
        p=sample();seen=set()
        for mode in MODES:
            q,k=draw(p,ready(),mode)
            if mode in ('off','auto'):self.assertIsNone(k);continue
            self.assertEqual(k,mode);self.assertNotEqual(q,p);seen.add(q)
        self.assertEqual(len(seen),10)
    def test_default_protected_and_no_spatial_noop(self):
        f=ready();p=sample()
        self.assertEqual(compose_catalog(p,f,"duet"),(p,None))
        for extra in ({'drum':True},{'kick_age':8},{'ai_gap':0},{'hold':True},{'ai_drum':'snare'},
                      {'native_gradient':0},{'ai_section':'drop'},{'ai_fade':0},{'mapped':False},{'weak_percussion':True}):
            self.assertEqual(draw(p,f|extra,'duet'),(p,None))
        for src in ((B,)*200,tuple([N]*100+[T]*100),(N,)*200):self.assertEqual(draw(src,f,'duet'),(src,None))
        self.assertEqual(draw(p,f|{'catalog_cue':{}},'duet'),(p,None))
    def test_rle_budget_palette_black_and_no_single_colour_collapse(self):
        rng=Random(93431)
        for n in range(28):
            p=[]
            while len(p)<200:
                p.extend([rng.choice((B,T,N,'#000203','#000302','#000001'))]*rng.randrange(1,24))
            p=tuple(p[:200])
            for mode in MODES:
                q,k=draw(p,ready(),mode)
                self.assertEqual(len(q),len(p));self.assertLessEqual(runs(q),runs(p));self.assertLessEqual(sum(x!=y for x,y in zip(q,p)),100)
                self.assertTrue(set(q)<=set(p));self.assertFalse(any(p[j]==p[j-1] and q[j]!=q[j-1] for j in range(1,len(p))))
                for x,y in zip(p,q):
                    if x==y:continue
                    xx,yy=bytes.fromhex(x[1:]),bytes.fromhex(y[1:])
                    self.assertEqual((sum(xx),max(xx),x==N),(sum(yy),max(yy),y==N))
                if k:self.assertGreaterEqual(len(set(q)-{N}),2)
    def test_invalid_data_and_codes(self):
        p=sample();f=ready()
        for key in ('bogus',[],2,None):self.assertEqual(draw(p,f,key),(p,None))
        self.assertEqual(draw(p,f|{'catalog_cue':{'strata':['bad',1]}},'strata'),(p,None))
        bad=("#0000zz",)+p[1:];self.assertEqual(draw(bad,f,'duet'),(bad,None))


class AutomaticMode(unittest.TestCase):
    def test_selection_is_stable_and_uses_only_available_cue(self):
        score,rows,l=Plan().fixture()
        plan=CatalogPlan(score,rows,l)
        for t in range(400,800,5):
            v=plan.at(t)
            if "auto" in v:self.assertIn(v["auto"],v)
        chosen={plan.at(t).get("auto") for t in range(400,800,5)}-{None}
        self.assertLessEqual(len(chosen),1)
        p=sample(); f=ready();f["catalog_cue"]["auto"]="bar"
        self.assertEqual(draw(p,f,"auto"),draw(p,f,"bar"))
        f["catalog_cue"]["auto"]="auto"
        self.assertEqual(draw(p,f,"auto"),(p,None))
