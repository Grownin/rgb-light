import unittest
from collections import Counter
from itertools import groupby

from instrument_plan import LayerEntries, ROLES
from original_composition import composition, extra_fill, dim_trail, entrance_slot


def rows(blocks):
    return [(*b, 50, 60, 0) for b in blocks for _ in range(25)]


def features(**more):
    f = dict(mapped=True, direct_fill=True, ai_section="verse", ai_age=5.,
             ai_left=7., kick_age=65, next_kick=120, position=14.0,
             instrument_spectrum=dict(warmth=.58, high_balance=.53, harmony_change=.31),
             instrument_layers={role: dict(level=.6, body=.6, active=True) for role in ROLES},
             instrument_entrances=[dict(role="voice", kind="entry", time_ms=12000, until_ms=15500),
                                   dict(role="other", kind="lift", time_ms=13000, until_ms=18000)],
             layer_entry="other_lift")
    f.update(more)
    return f


def shape(pixel):
    x = tuple(bytes.fromhex(pixel[1:]))
    return sum(x), max(x), bool(sum(x))


class IndependentCues(unittest.TestCase):
    def test_concurrent_entries_are_never_retimed(self):
        source=rows([(180 if i>=13 else 0, 160 if i>=12 else 0,
                      130 if i>=13 else 0, 145 if i>=12 else 0) for i in range(30)])
        plan=LayerEntries(source, [(0,1500,"verse")])
        # The oldest entry is not retrospectively renamed "voice".
        self.assertEqual({(c.role,c.tick) for c in plan.sample(620)[1]},
                         {("other",600),("bass",600)})
        layers,entrances,_=plan.sample(670)
        self.assertEqual(tuple(layers), ROLES)
        self.assertEqual({(c.role,c.tick) for c in entrances},
                         {("other",600),("bass",600),("voice",650),("drums",650)})
        self.assertTrue(all(x["active"] for x in layers.values()))
        self.assertEqual(layers["bass"]["attack"], round(50/255,3))
        self.assertEqual(layers["drums"]["attack"], round(60/255,3))
        self.assertTrue(all(isinstance(c.public()["time_ms"],int) for c in entrances))
        self.assertEqual(plan.sample(1500), ({},(),None))

    def test_reentry_after_exactly_two_seconds(self):
        values = [56]*10 + [0]*4 + [30]*12 + [56]*20
        plan=LayerEntries(rows([(v,0,0,0) for v in values]),[(0,2300,"verse")])
        self.assertIn(("voice","entry",700),[(c.role,c.kind,c.tick) for c in plan.cues])
        self.assertNotIn(("voice","lift",700),[(c.role,c.kind,c.tick) for c in plan.cues])
        self.assertTrue(plan.sample(700)[0]["voice"]["active"])

    def test_generic_lift_and_section_are_independent(self):
        source=rows([(200 if i>=19 else 0,0,0,85 if i<18 else 150) for i in range(40)])
        plan=LayerEntries(source, [(0,800,"intro"),(800,1000,"intro"),(1000,2000,"verse")])
        current=plan.sample(1060)[1]
        self.assertEqual({(c.role,c.kind,c.tick) for c in current},
                         {("other","lift",900),("voice","entry",950),("part","section",1000)})
        self.assertEqual(plan.leading(current),"other_lift")
        self.assertFalse(any(c.role=="part" and c.tick==800 for c in plan.cues))
        self.assertEqual(plan.sample(1060),plan.sample(1060))

    def test_spectral_brightness_and_confident_harmony(self):
        bass=[50,20,0,255,200,200,10,10]+[0]*8
        upper=[50,130,0,255,10,10,200,200]+[0]*8
        def chroma(note,confidence):
            return [255 if n==note else 0 for n in range(12)]+[0,confidence]
        source=rows([(0,0,0,0)]*16)
        frames=[bass]*200+[upper]*200
        sure=[chroma(0,180)]*20+[chroma(7,180)]*20
        plan=LayerEntries(source, [(0,800,"verse")],frames=frames,chroma=sure)
        low=plan.sample(100)[2]
        middle=plan.sample(400)[2]
        high=plan.sample(600)[2]
        self.assertGreater(high["warmth"],low["warmth"])
        self.assertGreater(high["high_balance"],low["high_balance"])
        self.assertEqual(middle["harmony_change"],1.)
        confused=LayerEntries(source,[(0,800,"verse")],frames=frames,chroma=[chroma(0,90)]*40)
        self.assertIsNone(confused.sample(400)[2]["harmony_change"])


class MusicalAreas(unittest.TestCase):
    def test_four_zones_keep_half_the_original_color(self):
        p=("#010102",)*200
        out,name=composition(p,features(),fine=True)
        self.assertEqual(name,"layers")
        self.assertLessEqual(len(tuple(groupby(out))),9)
        self.assertGreaterEqual(Counter(out)["#010102"],100)
        for center in (20,60,100,169):
            self.assertEqual(out[center],"#010201")
        self.assertTrue(all(shape(a)==shape(b) for a,b in zip(p,out)))

    def test_one_role_does_not_discharge_other_areas(self):
        p=("#010102",)*200
        active={role:dict(level=.8,body=.8,active=role=="bass") for role in ROLES}
        out,_=composition(p,features(instrument_layers=active,instrument_entrances=[]))
        self.assertEqual([i for i,(a,b) in enumerate(zip(p,out)) if a!=b],list(range(15,39)))

    def test_hold_only_calibrated_intensity_and_protect_old_core(self):
        f=features()
        self.assertTrue(entrance_slot(f,.16,.04,True,3.))
        self.assertEqual(extra_fill("#010102",f),"#010201")
        self.assertEqual(extra_fill("#000102",f),"#000201")
        for unchanged in ("#010101","#000000"):
            self.assertEqual(extra_fill(unchanged,f),unchanged)
            self.assertEqual(composition((unchanged,)*200,f)[0],(unchanged,)*200)
        derived,kind=composition(("#010203",)*200,f)
        self.assertEqual(kind,"layers-derived")
        self.assertEqual(set(derived),{"#010203","#010302"})
        self.assertTrue(all(shape(c)==shape("#010203") for c in derived))
        self.assertEqual(extra_fill("#070000",f),"#070000")
        p=("#010102",)*200
        for special in (dict(ai_fade=0),dict(ai_relight=1),dict(native_gradient=24),
                        dict(ai_gap=0),dict(ai_drum="snare"),dict(ai_pair=0),
                        dict(ai_trail=(2,40,1)),dict(ai_section="drop"),
                        dict(impact=True),dict(lit=True),dict(kick_age=16),dict(next_kick=15)):
            fixture=features(**special)
            frame,name=composition(p,fixture)
            legacy={k:v for k,v in fixture.items() if not k.startswith("instrument_")}
            if set(special) & {"ai_fade","ai_relight","native_gradient","impact","lit"}:
                self.assertEqual((frame,name),(p,None))
            else:
                self.assertEqual((frame,name),composition(p,legacy))
            self.assertEqual(extra_fill(p[0],fixture),p[0])
            self.assertFalse(entrance_slot(fixture,.16,.04,True,3.))
            self.assertEqual(dim_trail(p,("#000002",)*12,fixture),p)

    def test_quiet_old_modifiers_precede_color_and_do_not_replace_special(self):
        f=features(ai_section="bridge",composition_kind="orbit",stem_kit=.1,
                   ai_power=.30,kick_age=190,next_kick=500,instrument_entrances=[])
        p=("#010102",)*200
        self.assertEqual(extra_fill(p[0],f),"#010101")
        target,_=composition(p,f)
        self.assertEqual(target,p)  # Let the fill path handle a uniform dim.
        trail=f|{"ai_trail":(2,.4,1)}
        self.assertEqual(dim_trail(("#000003",)*200,("#000002",)*12,trail),
                         ("#000002",)*200)
        self.assertEqual(dim_trail(("#000003",)*200,("#000002",)*12,trail|{"ai_fade":0}),
                         ("#000003",)*200)

    def test_non_uniform_alignment_keeps_original_runs_and_dark_mask(self):
        pixels=("#000000",)*15+("#010102",)*24+("#000000",)*161
        f=features(instrument_layers={"bass":dict(active=True,body=.7,level=.8)},
                   instrument_entrances=[])
        out,kind=composition(pixels,f)
        self.assertEqual(kind,"layers")
        self.assertEqual([len(list(g)) for _,g in groupby(pixels)],[len(list(g)) for _,g in groupby(out)])
        self.assertTrue(all(shape(a)==shape(b) for a,b in zip(pixels,out)))


if __name__=="__main__":
    unittest.main()
