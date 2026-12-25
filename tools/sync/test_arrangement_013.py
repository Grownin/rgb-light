"""Direct arrangement detection/sender-invariant tests without sound/devices."""
from itertools import groupby
from unittest import TestCase
from unittest.mock import patch

from arrangement_013 import (Arrangement,Cue,ROLES,accent_existing,dropouts,
                             multi_withdrawals,rapid_bass,texture_changes)
from primary_analysis import RATE

TRACK="C · AI · Fixture"
UID="a"*64+"-800000"
A="#010102"; B="#010201"
FRAME=(A,)*53+(B,)*65+(A,)*82
F=dict(mapped=True,direct_fill=True,ai_section="verse",kick_age=95,next_kick=390,ai_left=5.,
       instrument_layers={"bass":{"active":True,"body":.63}})


def generic_data(gap=4,condition="guitar"):
    on=(-13.,-78.,-18.,-24.,-15.,-77.,-77.)
    if condition=="all":
        cut=(-40.,-78.,-78.,-78.,-78.,-77.,-77.)
    elif condition=="one":
        cut=(-14.,-78.,-78.,-24.,-15.,-77.,-77.)
    else:cut=(-15.,-78.,-78.,-78.,-15.,-77.,-77.)
    return [on]*14+[cut]*gap+[on]*18


class Cues(TestCase):
    def test_vocal_only_is_distinct_from_a_hard_cut(self):
        on=(-13.,-13.,-19.,-22.,-19.,-76.,-76.)
        vox=(-16.,-16.,-76.,-76.,-76.,-76.,-76.)
        silence=(-80.,)*7
        result=dropouts([on]*14+[vox]*5+[on]*18)
        self.assertEqual([c.kind for c in result],["layer-gap","layer-return"])
        self.assertEqual(result[0].start,2.8)
        self.assertEqual(result[0].remains,("vocals",))
        self.assertEqual(set(result[0].changes),{"bass","drums","guitar"})
        self.assertEqual(dropouts([on]*14+[silence]*5+[on]*18),())

    def test_multiple_layers_can_leave_guitar_instead_of_vocal(self):
        out=multi_withdrawals(generic_data())
        self.assertEqual([c.kind for c in out],["layer-gap","layer-return"])
        self.assertEqual(out[0].remains,("guitar",))
        self.assertEqual(out[0].changes,("bass","drums"))
        self.assertGreater(out[1].start,out[0].end)
        self.assertEqual(multi_withdrawals(generic_data(condition="all")),())
        self.assertEqual(multi_withdrawals(generic_data(condition="one")),())
        self.assertEqual(multi_withdrawals(generic_data(gap=1)),())

    def test_persistent_texture_not_only_mix_level_or_known_c_sections(self):
        old=(-14.,-77.,-75.,-55.,-17.,-75.,-24.)
        newer=(-14.,-77.,-75.,-25.,-17.,-75.,-70.)
        out=texture_changes([old]*55+[newer]*55,())
        self.assertEqual(len(out),1)
        self.assertEqual(set(out[0].changes),{"drums:up","other:down"})
        self.assertLessEqual(abs(out[0].evidence-11.),.8)
        self.assertEqual(texture_changes([old]*110,()),())
        louder=tuple(x+4 for x in old)
        self.assertEqual(texture_changes([old]*55+[louder]*55,()),())

    def test_fast_bass_groups_several_beats_into_one_cue(self):
        n=22*RATE
        onsets=[1.0+i*.66 for i in range(29)]
        bass=[(-19.,-5.) if any(p<=i*.04<p+.29 for p in onsets) else (-54.,-35.) for i in range(22*25)]
        rows=[(-14.,-66.,-19.,-26.,-44.,-74.,-42.)]*(22*5)
        b=dict(timebase={"frames":n},sources={"bass":{
            "dynamics":{},"amplitude_attacks_samples":[round(x*RATE) for x in onsets]}})
        with patch("arrangement_013._rows",return_value=bass):
            out=rapid_bass(b,rows)
        self.assertTrue(2<=len(out)<=4)
        self.assertTrue(all(c.kind=="bass-bed" and c.end-c.start>2.5 for c in out))
        self.assertTrue(all(y.start-x.start>=6 for x,y in zip(out,out[1:])))

    def test_calm_intro_veto_is_not_a_hardcoded_track(self):
        c=Cue("texture",1.,2.,1.,("vocals:down","instruments:up"),quiet_context=True)
        self.assertIsNone(accent_existing(FRAME,F|{"ai_section":"intro"},c,position=1.1,age=.04,room=(47,111,200)))
        self.assertIsNotNone(accent_existing(FRAME,F|{"ai_section":"outro"},c,position=1.1,age=.04,room=(47,111,200)))

    def test_existing_transport_lookahead_is_not_a_changed_musical_timestamp(self):
        cue=Cue("layer-gap",3.,3.8,3.16,("bass","drums"),("vocals",))
        plan=Arrangement(TRACK,UID,cuts=(cue,))
        self.assertIsNone(plan.at(2.9))
        self.assertIs(plan.at(2.9,slot=True),cue)
        self.assertIsNone(plan.at(2.7,slot=True))


class Output(TestCase):
    def test_exact_route_and_known_colors(self):
        cue=Cue("layer-gap",1.,2.0,1.16,("bass","drums"))
        out=accent_existing(FRAME,F,cue,position=1.12,age=.04,room=(47,111,200))
        self.assertIsNotNone(out)
        self.assertFalse(out.observed_pair)
        self.assertEqual([v for v,_ in groupby(FRAME)],[v for v,_ in groupby(out.pixels)])
        self.assertEqual([sorted(bytes.fromhex(c[1:])) for c in FRAME],
                         [sorted(bytes.fromhex(c[1:])) for c in out.pixels])
        self.assertEqual(sum(a!=b for a,b in zip(FRAME,out.pixels)),abs(out.offset))
        self.assertLessEqual(abs(out.offset),15)

    def test_protected_slow_weak_calibration_and_native_are_not_hooked(self):
        cue=Cue("texture",1.,2.,1.,("other:down","drums:up"))
        for x in ({"drum":True},{"ai_relight":.2},{"ai_downbeat":True},{"weak_mix_texture":True},
                  {"mapped":False},{"ai_left":.4},{"ai_pair":1},{"native_gradient":7}):
            self.assertIsNone(accent_existing(FRAME,F|x,cue,position=1.1,age=.04,room=(47,111,200)),x)
        self.assertIsNone(accent_existing(FRAME,F,cue,position=1.12,age=.31,room=(47,111,200)))
        self.assertIsNone(accent_existing((B,A)*100,F,cue,position=1.12,age=.04,room=(47,111,200)))
        self.assertIsNone(accent_existing((A,)*200,F,cue,position=1.12,age=.04,room=(47,111,200)))
