from itertools import groupby
import unittest

from room_composition import BLUE, TURQUOISE, compose_room


class RoomCompositionTest(unittest.TestCase):
    limits = (47, 111, 200)
    frame = (TURQUOISE,) * 47 + (BLUE,) * 64 + (TURQUOISE,) * 79 + ("#000000",) * 10
    f = dict(mapped=True, direct_fill=True, ai=True, ai_section="bridge", kick_age=100, next_kick=100,
             instrument_layers={"other": {"active": True, "body": .5}})

    def run_on(self, f=None, frame=None, limits=None, **flags):
        flags = dict(enabled=True, spatial_approved=True, protected=False) | flags
        return compose_room(frame or self.frame, self.f if f is None else f,
                            self.limits if limits is None else limits, **flags)

    def test_canopy_and_invariants(self):
        out, mode = self.run_on()
        self.assertEqual(mode, "room-canopy")
        self.assertEqual(out, (BLUE,) * 111 + (TURQUOISE,) * 79 + ("#000000",) * 10)
        self.assertLessEqual(len(list(groupby(out))), len(list(groupby(self.frame))))
        for a, b in zip(self.frame, out):
            aa, bb = bytes.fromhex(a[1:]), bytes.fromhex(b[1:])
            self.assertEqual((sum(aa), max(aa), any(aa)), (sum(bb), max(bb), any(bb)))

    def test_dialogue(self):
        f = self.f | {"instrument_layers": self.f["instrument_layers"] |
                      {"voice": {"active": True, "body": .42}}}
        out, mode = self.run_on(f)
        self.assertEqual(mode, "room-dialogue")
        self.assertEqual((out[10], out[80], out[180]), (BLUE, TURQUOISE, BLUE))

    def test_rise_keeps_middle(self):
        f = self.f | {"instrument_entrances": [{"role": "other", "kind": "lift"}]}
        out, mode = self.run_on(f)
        self.assertEqual(mode, "room-rise")
        self.assertEqual(out[47:111], self.frame[47:111])

    def test_opt_in_and_protection(self):
        for flags in ({}, {"enabled": True, "spatial_approved": True},
                      {"enabled": True, "protected": False}):
            self.assertEqual(compose_room(self.frame, self.f, self.limits, **flags),
                             (self.frame, None))
        for f in ({"kick_age": 8}, {"next_kick": 8}, {"ai_fade": False},
                  {"native_gradient": False}, {"instrument_layers": {}},
                  {"ai_section": "drop"}, {"weak_percussion": True}, {"mapped": False}):
            self.assertEqual(self.run_on(self.f | f), (self.frame, None))

    def test_invalid_layout_or_no_existing_ink(self):
        for b in ((47, 110, 199), (47, 47, 200), (0, 111, 200), (47.0, 111, 200)):
            self.assertEqual(self.run_on(limits=b), (self.frame, None))
        for p in ((BLUE,) * 200, ("#100000",) * 200, ("x",) * 200):
            self.assertEqual(self.run_on(frame=p), (p, None))

    def test_derived_preserves_budget_red_black_and_runs(self):
        p = ("#010302",) * 47 + ("#010203",) * 64 + ("#000004",) * 79 + ("#000000",) * 10
        out, mode = self.run_on(frame=p)
        self.assertEqual(mode, "room-canopy-derived")
        self.assertEqual(out, ("#010203",) * 111 + ("#000400",) * 79 + ("#000000",) * 10)
        self.assertLessEqual(len(list(groupby(out))), len(list(groupby(p))))
        for a, b in zip(p, out):
            aa, bb = bytes.fromhex(a[1:]), bytes.fromhex(b[1:])
            self.assertEqual((aa[0], sum(aa), max(aa), any(aa)),
                             (bb[0], sum(bb), max(bb), any(bb)))

    def test_boundary_does_not_create_run(self):
        p = (TURQUOISE,) * 71 + (BLUE,) * 60 + (TURQUOISE,) * 69
        out, mode = self.run_on(frame=p)
        # First run occupies 47/71 of desk, too little for the overlay.
        self.assertIsNone(mode)
        self.assertEqual(out, p)


if __name__ == "__main__":
    unittest.main()
