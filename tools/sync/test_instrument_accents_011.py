"""Colour-footprint regression at the boundary of already selected spatial frames."""
from itertools import groupby
from unittest import TestCase

from instrument_accents import BLUE, TURQUOISE, accent_bulk
from instrument_cues_v2 import CueEvent, CuePlan


TRACK="C · AI · Accent fixture 011"
UID="f"*64+"-80000"


def runs(p):
    return [sum(1 for _ in g) for _,g in groupby(p)]


class SmallerExistingRun(TestCase):
    def compare(self, small=True, protect=False):
        warm="#020101"; dark="#000000"
        pixels=tuple([dark]*47+[BLUE if small else "#010101"]*8+[warm]*10+[BLUE]*24+[warm]*111)
        e=CueEvent(1000,3500,0,"voice","pitch-up","local-pyin",3.)
        plan=CuePlan(TRACK,UID,(e,),(1000,))
        features=dict(mapped=True,direct_fill=True,ai_section="bridge",ai_age=3.,ai_left=3.,
            kick_age=58,next_kick=128,stem_voice=.45,
            instrument_layers={"voice":{"active":True,"body":.5}},
            _diagnostic={"track":TRACK,"position_s":2.})
        out=accent_bulk(pixels,features,plan,position=2.,age=.03,
                        room=(47,111,200),spatial_approved=True,protected=protect)
        return pixels,out

    def test_choose_eight_not_nearer_center_twenty_four(self):
        before,out=self.compare()
        self.assertIsNotNone(out)
        self.assertEqual((out.start,out.end),(47,55))
        self.assertEqual(out.pixels[47:55],(TURQUOISE,)*8)
        self.assertEqual(out.pixels[:47],before[:47])
        self.assertEqual(out.pixels[55:],before[55:])
        self.assertEqual(runs(before),runs(out.pixels))
        self.assertEqual(sum(a!=b for a,b in zip(before,out.pixels)),8)
        for a,b in zip(before,out.pixels):
            self.assertEqual(sorted(bytes.fromhex(a[1:])),sorted(bytes.fromhex(b[1:])))

    def test_only_valid_existing_run_keeps_previous_positive(self):
        before,out=self.compare(small=False)
        self.assertIsNotNone(out)
        self.assertEqual((out.start,out.end),(65,89))
        self.assertEqual(runs(before),runs(out.pixels))

    def test_no_alternative_on_protected_cue(self):
        self.assertIsNone(self.compare(protect=True)[1])
