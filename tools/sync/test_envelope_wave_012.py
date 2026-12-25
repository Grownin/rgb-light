"""Draft-only invariant checks; no app, music, devices or analysis."""
import math
from itertools import groupby
from unittest import TestCase

from envelope_wave_012 import (BassPulse, QuietFade, bass_patch, bass_pulses, calm_windows,
                               eligible_quiet, fade_color, fade_windows, hold_hue)
from primary_analysis import RATE


def frames(values):
    return tuple((a,b) for a,b in values for _ in range(25))


ROOM=(47,111,200)
PRIMARY="#010103"
SECOND="#010301"
VISIBLE=(PRIMARY,)*15+(SECOND,)*24+(PRIMARY,)*14+(SECOND,)*26+(PRIMARY,)*85+(SECOND,)*12+(PRIMARY,)*24
C=dict(mapped=True,ai_section="intro",kick_age=100,next_kick=550,ai_left=9.,direct_fill=True,
       instrument_layers={"bass":{"active":True,"body":.66}})


class Envelope(TestCase):
    def test_repeat_requires_three_sustained_onsets_and_only_then_builds_prepared_cues(self):
        peaks=(3.12,6.80,10.48)
        env=tuple((-17.,-8.) if any(z<=t/25<=z+1.6 for z in peaks) else (-48.,-32.) for t in range(15*25))
        events=bass_pulses(env,[round(x*RATE) for x in peaks],15.)
        self.assertEqual(tuple(x.onset for x in events),peaks)
        self.assertTrue(all(x.chain_proof>=peaks[-1] and x.start>x.onset for x in events))
        self.assertFalse(bass_pulses(env,[round(x*RATE) for x in peaks[:2]],15.))
        self.assertFalse(bass_pulses([(-14.,-2.)]*375,[round(x*RATE) for x in peaks],15.))

    def test_fade_must_be_long_not_an_instant_cut_and_never_crosses_recovery(self):
        mix=[-18.]*11+[-19.,-20.,-22.,-25.,-28.,-31.,-34.,-36.]+[-36.5]*9+[-24.,-21.]+[-16.]*6
        b=[-20.]*11+[-21.,-22.,-24.,-31.,-38.,-45.,-57.,-65.]+[-69.]*9+[-18.]*8
        answer=fade_windows(frames([(v,0) for v in mix]),frames([(v,-3) for v in b]))
        self.assertEqual(len(answer),1)
        e=answer[0]
        self.assertLess(e.first,e.evidence);self.assertLess(e.bottom,e.last)
        self.assertLess(e.last,28.)
        flat=[(-22.,0)]*len(mix)
        self.assertFalse(fade_windows(frames(flat),frames(flat)))
        instant=[(-20.,0)]*17+[(-40.,0)]*19
        self.assertFalse(fade_windows(frames(instant),frames(instant)))

    def test_native_override_vetoes_close_attack_special_and_noncalm(self):
        e=QuietFade(6.,11.,15.,22.,-19.,-36.)
        f=C|{"native_gradient":32}
        self.assertTrue(eligible_quiet(f,12.,.06,e))
        for patch in ({"next_kick":86},{"ai_omit":1},{"ai_fade":0.},
                      {"ai_relight":0.},{"drum":True},{"ai_section":"solo"},{"mapped":False}):
            self.assertFalse(eligible_quiet(f|patch,12.,.06,e),patch)
        self.assertFalse(eligible_quiet(f,12.,.26,e))
        self.assertFalse(eligible_quiet(f,22.3,.05,e))

    def test_fixed_brightness_fade_is_nonblack_and_monotone(self):
        e=QuietFade(6.,11.,15.,22.,-19.,-36.)
        colors=[fade_color("#010103",e.scale_at(x/5)) for x in range(35,110)]
        totals=[sum(bytes.fromhex(c[1:])) for c in colors]
        self.assertTrue(all(0<v<=5 for v in totals))
        self.assertEqual(totals,sorted(totals,reverse=True))
        self.assertEqual(len(set(colors)),3)
        self.assertIsNone(fade_color("#000000",.6))

    def test_calm_hue_never_damps_nonmatching_levels_or_mandatory(self):
        steady=[(-21.,0),(-20.,0)]*9
        self.assertTrue(calm_windows(frames(steady)))
        self.assertFalse(calm_windows(frames([(-38.,0),(-12.,0)]*9)))
        self.assertTrue(hold_hue(C,"#010103","#010301",.2))
        self.assertFalse(hold_hue(C,"#010103","#000301",.2))
        self.assertFalse(hold_hue(C,"#010103","#010301",.4))
        self.assertFalse(hold_hue(C|{"drum":True},"#010103","#010301",.2))
        self.assertFalse(hold_hue(C|{"ai_fade":.2},"#010103","#010301",.2))


class Spatial(TestCase):
    def test_wave_repositions_one_boundary_on_existing_cool_hues_only(self):
        cue=BassPulse(12.0,12.18,15.50,3.7,19.60)
        first=bass_patch(VISIBLE,C,cue,12.4,.055,ROOM)
        crest=bass_patch(VISIBLE,C,cue,14.1,.07,ROOM)
        self.assertIsNotNone(first);self.assertIsNotNone(crest)
        self.assertEqual(first.palette,"already-present-not-calibrated")
        self.assertNotEqual(first.boundary,crest.boundary)
        for variant in (first,crest):
            self.assertEqual(200,len(variant.pixels))
            self.assertEqual(list(k for k,_ in groupby(VISIBLE)),list(k for k,_ in groupby(variant.pixels)))
            self.assertEqual(set(variant.pixels),set(VISIBLE))
            self.assertEqual(sum(a!=b for a,b in zip(VISIBLE,variant.pixels)),abs(variant.offset))
            self.assertTrue(all(ROOM[0]<=i<ROOM[1] for i in range(200) if VISIBLE[i]!=variant.pixels[i]))
            self.assertEqual([sorted(bytes.fromhex(c[1:])) for c in VISIBLE],
                             [sorted(bytes.fromhex(c[1:])) for c in variant.pixels])
        self.assertIsNone(bass_patch(VISIBLE,C|{"weak_mix_texture":True},cue,12.4,.055,ROOM))
        self.assertIsNone(bass_patch(VISIBLE,C|{"lit":True},cue,12.4,.055,ROOM))
        self.assertIsNone(bass_patch((PRIMARY,)*200,C,cue,12.4,.055,ROOM))
        self.assertIsNone(bass_patch(VISIBLE,C,cue,14.1,.4,ROOM))
