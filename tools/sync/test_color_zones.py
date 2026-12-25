import itertools
import math
import unittest
from color_zones import propose_zones, LayerEntries, entry_fill, role_color, ROLES, TonePlan, temperature_color, tone_zones, quiet_bulk_slot


def features(**more):
    return dict(dict(mapped=True,direct_fill=True,ai_section='verse',
                     ai_age=4.,ai_left=8.,kick_age=100,next_kick=400),**more)


def spans(pixels):
    return tuple(len(list(g)) for _,g in itertools.groupby(pixels))


class ColorZones(unittest.TestCase):
    def test_known_pair_and_original_left_half(self):
        source=["#010201"]*200
        result=propose_zones(source,features(),allow_uniform=True)
        self.assertEqual(result,("#010201",)*100+("#010102",)*100)
        self.assertEqual(source,["#010201"]*200)
        self.assertIsNone(propose_zones(source,features()))

    def test_all_original_codes_budget_and_zero(self):
        for rgb in itertools.product(range(8),repeat=3):
            if sum(rgb)>7:continue
            s="#"+bytes(rgb).hex(); old=(s,)*200
            out=propose_zones(old,features(),allow_uniform=True)
            if out is None:continue
            self.assertNotEqual(out,old)
            self.assertEqual(spans(out),(100,100))
            for target in set(out):
                v=bytes.fromhex(target[1:])
                self.assertEqual((sum(v),max(v)),(sum(rgb),max(rgb)))
                self.assertEqual(any(v),any(rgb))
                self.assertTrue(sum(1 for k in v if k)>=2)
        for s in ("#000000","#020000","#010101","#070000"):
            self.assertIsNone(propose_zones((s,)*200,features(),allow_uniform=True))

    def test_original_bulk_runs_and_mask_preserved(self):
        p=("#010201","#010201","#000000","#000000")*50
        out=propose_zones(p,features(ai_pair=0,next_kick=110))
        self.assertIsNotNone(out)
        self.assertEqual(spans(p),spans(out))
        for a,b in zip(p,out):
            old,new=bytes.fromhex(a[1:]),bytes.fromhex(b[1:])
            self.assertEqual((sum(old),max(old),bool(sum(old))),(sum(new),max(new),bool(sum(new))))

    def test_no_hash_shimmer_or_run_split(self):
        p=("#010201",)*130+("#000000",)*70
        self.assertIsNone(propose_zones(p,features()))
        p=("#010102",)*100+("#010201",)*100
        self.assertIsNone(propose_zones(p,features())) # would merge
        p=("#010201",)*200
        self.assertEqual(propose_zones(p,features(stem_voice=.1),allow_uniform=True),
                         propose_zones(p,features(stem_voice=.91),allow_uniform=True))

    def test_fail_closed(self):
        p=("#010201",)*200
        for f in (features(impact=True),features(drum=True),features(lit=True),
                  features(hold=True),features(reserve_bass=True),features(ai_cut=.1),
                  features(ai_fifth=0),features(ai_gap=0),features(ai_fade=0),
                  features(ai_relight=0),features(ai_snare=.1),features(ai_drum='tom'),
                  features(ai_section='break'),features(structure='drop'),features(native_gradient=20),
                  features(next_kick=199),features(kick_age=59),features(ai_left=1.98),features(ai_age=.6),
                  features(kick_age=True),features(next_kick=math.nan),features(ai_section=None),
                  {},None,features(mapped=False),features(direct_fill=False)):
            self.assertIsNone(propose_zones(p,f,allow_uniform=True))
        for x in ((p[0],)*199,("#abcdxy",)*200,("#1020ff",)*200,(" 010201",)*200,()):
            self.assertIsNone(propose_zones(x,features(),allow_uniform=True))
        p=("#010201","#000000")*100
        for f in (features(kick_age=59),features(next_kick=79),features(ai_section='drop'),
                  features(impact=True),features(native_gradient=9)):
            self.assertIsNone(propose_zones(p,f))

class InstrumentEntries(unittest.TestCase):
    def test_sustained_entries_and_seek(self):
        rows=[]
        for i in range(40):
            rows.extend([[180 if 12<=i<22 else 0,160 if 25<=i else 0,
                          150 if 2<=i<8 else 0, 0,0,0,0]]*25)
        plan=LayerEntries(rows,[(0,500,"intro"),(500,1000,"intro"),(1000,2000,"verse")])
        self.assertEqual(plan.events,[(100,"drums"),(600,"voice"),(1250,"bass")])
        self.assertEqual(plan.at(1290),"bass")
        self.assertEqual(plan.at(110),"drums")  # arbitrary seek is deterministic
        self.assertIsNone(plan.at(500))
        self.assertIsNone(plan.at(2000))

    def test_new_layer_in_already_active_other_stem(self):
        rows=[]
        for i in range(40):
            rows.extend([[0,0,0,85 if i<18 else 150,0,0,0]]*25)
        p=LayerEntries(rows,[(0,2000,"verse")])
        self.assertIn((900,"other_lift"),p.events)
        self.assertEqual(p.at(1100),"other_lift")
    def test_role_colors_invariant_and_dips(self):
        for role in (*ROLES,"part"):
            for rgb in itertools.product(range(8),repeat=3):
                if sum(rgb)>7: continue
                old="#"+bytes(rgb).hex()
                new=role_color(old,role)
                self.assertEqual(sorted(bytes.fromhex(new[1:])),sorted(rgb))
                for age in (0,10,20,80):
                    self.assertEqual(entry_fill(old,features(layer_entry=role,kick_age=age,drum=age==0)),new)
                for special in ("ai_fade","ai_relight","ai_gap","native_gradient","ai_pair"):
                    self.assertEqual(entry_fill(old,features(layer_entry=role,**{special:0})),old)

    def test_role_zones_differ_but_do_not_change_mask(self):
        p=("#010201",)*200
        v=propose_zones(p,features(layer_entry="voice"),allow_uniform=True)
        d=propose_zones(p,features(layer_entry="drums"),allow_uniform=True)
        self.assertNotEqual(v,d)
        for out in (v,d):
            self.assertTrue(all(sorted(bytes.fromhex(x[1:]))==[1,1,2] for x in out))
        self.assertIsNone(propose_zones(p,features(layer_entry="voice",drum=True),allow_uniform=True))

class MusicalTemperature(unittest.TestCase):
    def test_low_vs_high_and_seek(self):
        low=[50,20,0,255,200,200,10,10]+[0]*8
        high=[50,130,0,255,10,10,200,200]+[0]*8
        stem=[0,0,0,0,0,0,0]
        plan=TonePlan([low]*250+[high]*250,[stem]*500)
        self.assertLess(plan.at(100),plan.at(800))
        self.assertEqual(plan.at(100),plan.at(100))
        self.assertIsNone(TonePlan([],[]).at(0))
    def test_temperature_digital_invariant(self):
        for rgb in itertools.product(range(8),repeat=3):
            if sum(rgb)>7:continue
            old="#"+bytes(rgb).hex()
            for tone in range(5):
                out=temperature_color(old,tone)
                self.assertEqual(sorted(bytes.fromhex(out[1:])),sorted(rgb))
        self.assertNotEqual(temperature_color("#020001",0),temperature_color("#020001",4))
    def test_patterns_preserve_existing_pixel_intensity_and_boundaries(self):
        for group in (1,2,3):
            p=tuple("#020001" if (i//group)%2==0 else "#000000" for i in range(200))
            out=tone_zones(p,features(tone_band=1,ai_pair=0))
            self.assertIsNotNone(out)
            self.assertEqual(spans(out),spans(p))
            self.assertTrue(all(sorted(bytes.fromhex(x[1:]))==sorted(bytes.fromhex(y[1:])) for x,y in zip(p,out)))
        p=("#020001",)*200
        for role in ("voice","bass","drums",None):
            out=tone_zones(p,features(tone_band=0,layer_entry=role),allow_uniform=True)
            self.assertIsNotNone(out)
            self.assertLessEqual(len(spans(out)),6)
            self.assertEqual(sum(spans(out)),200)
            self.assertEqual(len(set(out)),2)
        self.assertIsNone(tone_zones(p,features(tone_band=0,ai_fade=0),allow_uniform=True))
    def test_slot_protection(self):
        f=features(tone_band=2,next_kick=140,ai_left=2.)
        self.assertTrue(quiet_bulk_slot(f,.20,.05,True,2.))
        self.assertFalse(quiet_bulk_slot(f,None,.05,True,2.))
        self.assertFalse(quiet_bulk_slot(f,.41,.05,True,2.))
        self.assertFalse(quiet_bulk_slot(f|{"drum":True},.20,.05,True,2.))
        self.assertFalse(quiet_bulk_slot(f|{"next_kick":20},.20,.05,True,2.))
        self.assertFalse(quiet_bulk_slot(f|{"ai_left":.2},.20,.05,True,2.))
        self.assertTrue(quiet_bulk_slot(f|{"next_kick":500,"ai_left":5.},None,.05,True,2.))

if __name__=="__main__":
    unittest.main()
