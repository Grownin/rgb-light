import math
import random
import threading
import unittest
from itertools import groupby
from unittest.mock import patch

from engine import Sync, FRAME_INTERVAL
from music_engine import Analyzer, RATE, HOP, DT
from music_visuals import (Renderer, SceneDirector, settings, DEFAULTS, SCENES,
                           GENRES, FLASH_INTERVAL, quantize, expand)
from test_sync import FakeGlowmote


def signal(hz, seconds, interval=0, volume=.4):
    period = round(interval * RATE)
    for n in range(round(seconds / DT)):
        yield [int(32767 * volume * math.sin(i * math.tau * hz / RATE))
               if not period or i % period < 900 else 0
               for i in range(n*HOP, (n+1)*HOP)]


def quiet():
    return Analyzer().process([0]*HOP)


class Detector(unittest.TestCase):
    def test_kicks(self):
        for bpm in (90, 120, 150):
            a = Analyzer()
            frames = [a.process(block) for block in signal(80, 6, 60/bpm)]
            self.assertAlmostEqual(frames[-1]["tempo"], bpm, delta=3)
            self.assertEqual(frames[-1]["melody_tempo"], 0)
            self.assertAlmostEqual(sum(f["drum"] for f in frames), bpm/10, delta=1)

    def test_melody(self):
        a = Analyzer()
        frames = [a.process(block) for block in signal(440, 5, .8)]
        self.assertAlmostEqual(frames[-1]["melody_tempo"], 75, delta=2)
        self.assertEqual(frames[-1]["tempo"], 0)
        self.assertEqual(frames[1]["note"], "A")
        self.assertTrue(frames[-1]["key"].startswith("A"))
        # A full window avoids the broadband leading edge of the gated note.
        tone = Analyzer()
        for block in signal(440, .24):
            steady = tone.process(block)
        self.assertAlmostEqual(steady["centroid"] * 4000, 440, delta=20)
        for block in signal(0, 3):
            f = a.process(block)
        self.assertEqual(f["structure"], "quiet")
        self.assertFalse(f["onset"] or f["tempo"] or f["melody_tempo"])

    def test_bands(self):
        for i, hz in enumerate((40, 100, 440, 2200)):
            a = Analyzer()
            for block in signal(hz, .6, volume=.08):
                f = a.process(block)
            self.assertEqual(f["bands"].index(max(f["bands"])), i)

    def test_structure(self):
        a = Analyzer()
        for block in signal(440, 3, volume=.025):
            a.process(block)
        states = [a.process(block)["structure"] for block in signal(80, 1, volume=.8)]
        self.assertIn("drop", states)
        for block in signal(80, 4):
            a.process(block)
        states = [a.process(block)["structure"] for block in signal(440, 1, volume=.02)]
        self.assertIn("breakdown", states)


class Scenes(unittest.TestCase):
    def test_lockout_and_no_repeat(self):
        for mode in ("Авто", "Рандом"):
            d = SceneDirector(random.Random(5))
            f = quiet() | dict(tempo=120, structure="verse")
            cfg = DEFAULTS | dict(mode=mode, speed=100)
            last = d.choose(f, cfg)
            f["structure"] = "quiet"
            for _ in range(399):
                self.assertEqual(d.choose(f, cfg), last)
            for _ in range(2):
                picked = d.choose(f, cfg)
            self.assertNotEqual(picked, last)
            if mode == "Авто":
                self.assertIn(picked, ("Сияние", "Дыхание"))
            self.assertNotEqual(d.choose(f, cfg, True), picked)

    def test_fixed_and_blend(self):
        r, f = Renderer(8), quiet()
        cfg = DEFAULTS | dict(mode="Фиксированная сцена", scene="Волна")
        for _ in range(500):
            frame, name = r.render(f, cfg)
            self.assertEqual(name, "Волна")
        next_frame, name = r.render(f, cfg, True)
        self.assertNotEqual(name, "Волна")
        self.assertLess(max(abs(a-b) for p,q in zip(next_frame,frame)
                            for a,b in zip(p,q)), .02)

    def test_genres_and_validation(self):
        for genre in GENRES:
            cfg = settings(dict(genre=genre))
            self.assertIn(SceneDirector(random.Random(2)).choose(quiet(), cfg), GENRES[genre][1])
        for bad in ([], {"speed":101}, {"offset":False}, {"scene":"x"}, {"brightness":100}):
            with self.assertRaises(ValueError):
                settings(bad)

    def test_colors_length_and_current_proxy(self):
        f = quiet() | dict(bands=[.9,.8,.6,.7], structure="verse", energy=.7, envelope=.7)
        for name in SCENES:
            r = Renderer(7)
            cfg = DEFAULTS | {"mode":"Фиксированная сцена","scene":name,"palette":"Спектр"}
            for _ in range(45):
                frame, _ = r.render(f, cfg)
            for b in (1,2,3):
                zones = [quantize(pixel, b) for pixel in frame]
                pixels = expand(zones)
                self.assertEqual(len(pixels), 200)
                self.assertLessEqual(len(list(groupby(pixels))), 12)
                self.assertTrue(all(sum(bytes.fromhex(p[1:])) <= b * 255 // 100 for p in zones))
                if name == "Орбита" and b == 2:
                    self.assertGreater(len(set(zones)), 4)
                    self.assertTrue(any(min(sorted(bytes.fromhex(p[1:]))[1:]) for p in zones))

    def test_peak_gate(self):
        r = Renderer(3)
        events = []
        f = quiet() | dict(onset=True, drum=True, energy=1, flux=1, structure="drop")
        cfg = DEFAULTS | dict(mode="Фиксированная сцена", scene="Пик")
        for i in range(125):
            f["time"] = i * DT
            r.render(f, cfg)
            if r.last_flash == f["time"]:
                events.append(f["time"])
        self.assertGreater(len(events), 5)
        self.assertTrue(all(b-a >= FLASH_INTERVAL for a,b in zip(events, events[1:])))
        self.assertGreaterEqual(FRAME_INTERVAL * 2, 1/3)


class Transport(unittest.TestCase):
    def setUp(self):
        self.pilot = "C · AI · Monolith"
        def available():
            return ("Авто · music CLI", self.pilot), {}
        def select(pilot, name):
            pilot.name, pilot.neural, pilot.tracker = name, object(), object()
        def apply(pcm, features, cfg, *args):
            features.update(mapped=True,next_kick=1000)
        for fixture in (patch("engine.neural_choices", side_effect=available),
                        patch("engine.Pilot.select", autospec=True, side_effect=select),
                        patch("engine.Pilot.apply", side_effect=apply),
                        patch("engine.Pilot.paint", side_effect=lambda frame,*args:frame)):
            fixture.start()
            self.addCleanup(fixture.stop)

    def service(self, proxy):
        result = Sync(proxy)
        # Legacy transport tests intentionally use simplified mapped fixtures without a raw position.
        # The v2 sender's epoch/deadline cases have their own position-aware test_send_policy.py.
        result.command("settings", options={"pilot": self.pilot, "scheduler_v2":False})
        return result

    def test_c_without_confirmed_playhead_holds_without_writes(self):
        proxy = FakeGlowmote()
        service = self.service(proxy)
        with patch("sources.live_audio", return_value=signal(120,.12)), patch("engine.Pilot.apply"):
            service.run_music(threading.Event())
        self.assertFalse(proxy.calls)
        self.assertIn("новые команды не отправляются", service.state()["features"]["pilot_status"])

    def test_first_manual_scene_never_repeats_configured_scene(self):
        cfg=DEFAULTS|dict(mode="Фиксированная сцена",scene="Орбита")
        for seed in range(60):
            director=SceneDirector(random.Random(seed))
            self.assertNotEqual(director.choose(quiet(),cfg,True),cfg["scene"])

    def test_low_note_fill_uses_direct_command(self):
        from engine import DEVICE
        proxy=FakeGlowmote()
        proxy.device=DEVICE
        service=self.service(proxy)
        def apply(pcm,f,cfg,*args):
            f.update(mapped=True,next_kick=1000,direct_fill=True)
        with patch("sources.live_audio",return_value=signal(120,.12)), \
                patch("engine.Pilot.apply",side_effect=apply), \
                patch("engine.Pilot.paint",return_value=[(0.,0.,.6)]*12):
            service.run_music(threading.Event())
        self.assertEqual([k for k,_ in proxy.calls if k!="status"],["diy","diy_fill"])
        self.assertEqual(proxy.calls[-1][1]["rgb"],"000003")

    def test_native_intro_handoff_and_seek(self):
        from engine import DEVICE
        proxy=FakeGlowmote()
        proxy.device=DEVICE
        service=self.service(proxy)
        scene=threading.Event()
        original=proxy.api
        def send(path,**body):
            result=original(path,**body)
            if path=="scene_effect":
                scene.set()
            return result
        proxy.api=send
        stages=iter((True,True,False,True))
        def apply(pcm,f,cfg,*args):
            f.update(mapped=True,next_kick=1000)
            if next(stages):
                f.update(native_gradient=25,pilot_status="B")
        def feed(stop):
            yield from signal(120,.04)
            self.assertTrue(scene.wait(1))
            scene.clear()
            yield from signal(120,.08)
            self.assertTrue(proxy.sent.wait(1))
            yield from signal(120,.04)
            self.assertTrue(scene.wait(1))
        with patch("sources.live_audio",feed),patch("engine.Pilot.apply",side_effect=apply), \
             patch("engine.Renderer.render",return_value=([(0.,0.,.6)]*12,"Орбита")):
            service.run_music(threading.Event())
        calls=[k for k,_ in proxy.calls if k!="status"]
        self.assertEqual(calls,["diy","scene_effect","diy","diy_upload","diy","scene_effect","color"])
        effects=[data for op,data in proxy.calls if op=="scene_effect"]
        self.assertEqual([e["speed"] for e in effects],[25,25])

    def test_optional_color_split_preserves_the_following_drum_fill(self):
        from engine import DEVICE
        proxy=FakeGlowmote()
        proxy.device=DEVICE
        service=self.service(proxy)
        service.command("settings", options={"color_separation":True})
        phases=iter(range(3))
        def apply(pcm,f,cfg,*args):
            i=next(phases)
            f.update(mapped=True, direct_fill=i != 0, kick_age=1 if i==2 else 75,
                     next_kick=250 if i==1 else 30, drum=i==2, impact=i==2)
        def feed(stop):
            for i in range(3):
                yield next(iter(signal(120,.04)))
                self.assertTrue(proxy.sent.wait(1))
                proxy.sent.clear()
        original=proxy.api
        def send(path,**params):
            result=original(path,**params)
            if path=="diy_fill":
                proxy.sent.set()
            return result
        proxy.api=send
        def decorate(pixels,features,*,allow_uniform=False):
            return tuple(["#030000"]*100+["#000003"]*100) if allow_uniform else None
        renderer=iter([[(0,0,.6)]*6+[(0,0,.8)]*6,[(0,0,.6)]*12,[(0,0,.4)]*12])
        with patch("sources.live_audio",feed),patch("engine.Pilot.apply",side_effect=apply), \
             patch("engine.Renderer.render",side_effect=lambda *a:(next(renderer),"Орбита")), \
             patch("engine.propose_zones",side_effect=decorate):
            service.run_music(threading.Event())
        writes=[(name,data) for name,data in proxy.calls if name!="status"]
        self.assertEqual([name for name,_ in writes],["diy","diy_upload","diy_upload","diy_fill"])
        self.assertEqual(writes[2][1]["pixels"],tuple(["#030000"]*100+["#000003"]*100))
        self.assertEqual(writes[3][1],{"leds":200,"rgb":"000002","brightness":2})

    def test_original_art_full_hit_after_compact_pattern(self):
        from engine import DEVICE
        proxy=FakeGlowmote()
        proxy.device=DEVICE
        service=self.service(proxy)
        service.command("settings", options={"color_separation":True})
        phases=iter(range(3))
        def apply(pcm,f,cfg,*args):
            i=next(phases)
            f.update(mapped=True, direct_fill=i!=0, ai_section="verse",
                     ai_age=5.,ai_left=5.,position=10.,tone_band=4,
                     composition_kind="metal",composition_phase=0,
                     kick_age=1 if i==2 else 90,next_kick=20 if i==2 else 400,
                     drum=i==2,impact=i==2)
        def feed(stop):
            for _ in range(3):
                yield next(iter(signal(120,.04)))
                self.assertTrue(proxy.sent.wait(1))
                proxy.sent.clear()
        original=proxy.api
        def send(path,**params):
            result=original(path,**params)
            if path=="diy_fill":
                proxy.sent.set()
            return result
        proxy.api=send
        renderer=iter([[(0,0,.6)]*6+[(0,0,.8)]*6,[(0,0,.8)]*12,[(0,0,.4)]*12])
        with patch("sources.live_audio",feed),patch("engine.Pilot.apply",side_effect=apply), \
             patch("engine.Renderer.render",side_effect=lambda *a:(next(renderer),"Орбита")):
            service.run_music(threading.Event())
        writes=[(name,data) for name,data in proxy.calls if name!="status"]
        self.assertEqual([name for name,_ in writes],["diy","diy_upload","diy_upload","diy_fill"])
        self.assertGreater(len(set(writes[2][1]["pixels"])),1)
        self.assertEqual(writes[3][1],{"leds":200,"rgb":"000002","brightness":2})
        state=service.state()
        self.assertEqual(len(state["composition_zones"]),200)
        self.assertEqual(set(state["zones"]),{"#000002"})

    def test_rejected_gradient_returns_to_diy(self):
        from engine import DEVICE
        proxy=FakeGlowmote()
        proxy.device=DEVICE
        original=proxy.api
        def send(path,**body):
            if path=="scene_effect":
                raise RuntimeError("unsupported")
            return original(path,**body)
        proxy.api=send
        def apply(pcm,f,cfg,*args):
            f.update(mapped=True,next_kick=1000,native_gradient=25,pilot_status="C")
        with patch("sources.live_audio",return_value=signal(120,.12)),patch("engine.Pilot.apply",side_effect=apply):
            self.service(proxy).run_music(threading.Event())
        self.assertTrue(proxy.sent.is_set())

    def test_full_music_frame(self):
        proxy = FakeGlowmote()
        service = self.service(proxy)
        self.addCleanup(service.stop)

        def feed(stop):
            yield from signal(100, .4)
            stop.wait(2)

        with patch("sources.live_audio", feed):
            service.command("music", options=dict(palette="Спектр"))
            self.assertTrue(proxy.sent.wait(1))
            service.stop()
        self.assertEqual([p for p,_ in proxy.calls][-2:], ["diy", "diy_upload"])
        self.assertEqual(len(proxy.calls[-1][1]["pixels"]), 200)

    def test_fixed_next_and_live_settings(self):
        service = self.service(None)
        resume, advanced = threading.Event(), threading.Event()

        def feed(stop):
            yield from signal(120, .16)
            resume.wait(1)
            yield from signal(440, .24)
            advanced.set()
            stop.wait(1)

        with patch("sources.live_audio", feed):
            try:
                service.command("music", options={"mode":"Фиксированная сцена", "scene":"Орбита"})
                service.command("next")
                resume.set()
                self.assertTrue(advanced.wait(1))
                selected = service.state()["settings"]["scene"]
                self.assertNotEqual(selected, "Орбита")
                service.command("settings", 1, options={"saturation":80})
                self.assertEqual(service.state()["brightness"], 1)
                self.assertEqual(service.state()["settings"]["scene"], selected)
            finally:
                service.stop()

    def test_delay_and_preview(self):
        service = self.service(None)
        service.command("settings", options={"offset":120})
        with patch("sources.live_audio", return_value=signal(440, .16)):
            service.run_music(threading.Event())
        state = service.state()
        self.assertAlmostEqual(state["features"]["time"], .04)
        self.assertEqual(len(state["zones"]), 12)
        self.assertIsNone(state["latency"])

    def test_expired(self):
        proxy = FakeGlowmote()
        service = self.service(proxy)
        service._last_seen -= 20
        with patch("sources.live_audio", return_value=signal(80,.2)):
            service.run("music", None, threading.Event())
        self.assertIn("Панель", service.state()["message"])
        self.assertFalse(proxy.calls)


class BassRhythm(unittest.TestCase):
    def test_kick_range_and_reject_treble(self):
        for hz in (39, 70, 94, 125, 133, 220, 440, 2800):
            a = Analyzer()
            frames = [a.process(x) for x in signal(hz, 2, .5)]
            self.assertEqual(sum(f["drum"] for f in frames), 4 if hz < 135 else 0, hz)
            if hz > 200:
                self.assertLess(max(f["low_level"] for f in frames), .2)

    def test_soft_pulses_keep_hue_and_never_cut_to_black(self):
        r = Renderer(1)
        f = quiet()
        for i in range(35):
            before, _ = r.render(f | dict(time=i*DT), DEFAULTS)
        after, _ = r.render(f | dict(time=35*DT, drum=True, strong_bass=True, rms=.25, structure="verse", low_level=1.), DEFAULTS)
        jumps = sum(max(b) - max(a) > .22 for a,b in zip(before,after))
        self.assertEqual(jumps, 4)
        self.assertNotIn("#000000", [quantize(c, 1) for c in after])
        import colorsys
        for a, b in zip(before, after):
            h1, h2 = colorsys.rgb_to_hsv(*a)[0], colorsys.rgb_to_hsv(*b)[0]
            self.assertLess(abs((h1-h2+.5)%1-.5), .01)

    def test_rare_contrast_and_red(self):
        r = Renderer(2)
        f = quiet() | dict(heat=1., low_level=.9, strong_bass=True, rms=.3, structure="drop")
        events = []
        previous = False
        for i in range(300):
            rgb, _ = r.render(f | dict(time=i*DT, drum=i%10==0), DEFAULTS)
            contrast = r.rhythm.info["contrast"]
            if contrast and not previous:
                events.append(i*DT)
            previous = contrast
        self.assertEqual(len(events), 2)
        self.assertGreaterEqual(events[1]-events[0], 9)
        self.assertGreater(sum(red > max(g,b) for red,g,b in rgb), 6)

    def test_optional_blackouts(self):
        for mode, count in (("По зонам",4), ("Вся лента",12), ("Мягкий ритм",0)):
            a, r = Analyzer(), Renderer(3)
            cfg = settings(dict(blink=mode))
            frames = [r.render(a.process(x), cfg)[0] for x in signal(80, .32, .5)]
            self.assertEqual(sum(quantize(c,2) == "#000000" for c in frames[-1]),count)

    def test_explicit_blink_prediction_is_bounded(self):
        a, r = Analyzer(), Renderer(2)
        cfg = settings(dict(blink="По зонам"))
        hits = []
        for x in signal(80, 4.68, .5):
            f = a.process(x)
            r.render(f, cfg, transport=.18)
            if r.rhythm.info["hit"] > len(hits):
                hits.append(f["time"])
        self.assertEqual(len(hits),10)
        self.assertLess(hits[-1],4.5)
        # The first missing kick is unknowable at prediction time. Once
        # missed, the clock must never keep flashing into the pause.
        for x in signal(0, 2):
            r.render(a.process(x), cfg, transport=.18)
        self.assertLessEqual(r.rhythm.count,11)
        self.assertTrue(all(b-a > .35 for a,b in zip(hits,hits[1:])))

    def test_steady_light_without_confirmed_impact(self):
        for hz, volume, interval, mode in ((0, 0, 0, "Мягкий ритм"),
                                           (80, .025, .5, "Мягкий ритм"),
                                           (440, .05, .5, "Мягкий ритм"),
                                           (80, .4, .5, "Только цвет")):
            a, r = Analyzer(), Renderer(7)
            frames = set()
            cfg = settings(dict(blink=mode))
            for pcm in signal(hz, 8, interval, volume):
                frame, _ = r.render(a.process(pcm), cfg, transport=.20)
                frames.add(tuple(quantize(pixel, 2) for pixel in frame))
                for brightness in (1, 2, 3):
                    self.assertEqual({sum(bytes.fromhex(quantize(c, brightness)[1:])) for c in frame},
                                     {round(.58 * (brightness*255//100))})
            self.assertEqual(r.rhythm.count, 0)
            if hz == 0:
                self.assertEqual(len(frames), 1)
            else:
                self.assertGreater(len(frames), 1)

    def test_soft_never_anticipates_a_missing_beat(self):
        a, r = Analyzer(), Renderer(2)
        for block in signal(80, 4.68, .5):
            f = a.process(block)
            count = r.rhythm.count
            r.render(f, DEFAULTS, transport=.24)
            if count != r.rhythm.count:
                self.assertTrue(f["drum"] and f["strong_bass"])
        self.assertEqual(r.rhythm.count, 10)
        for block in signal(0, 2):
            r.render(a.process(block), DEFAULTS, transport=.24)
        self.assertEqual(r.rhythm.count, 10)


class DenseMusic(unittest.TestCase):
    @staticmethod
    def mix(kicks=True):
        # Continuous bass and upper partial mask the 55 Hz drum in the RMS.
        for n in range(150):
            yield [int(32767 * (.27 * math.sin(math.tau * 94 * k / RATE)
                                + .22 * math.sin(math.tau * 1723 * k / RATE)
                                + (.21 * math.sin(math.tau * 55 * k / RATE)
                                   if kicks and k % 4000 < 900 else 0.)))
                   for k in range(n * HOP, (n + 1) * HOP)]

    def test_masked_kick_boosts_only_one_group_and_returns_to_baseline(self):
        analyzer, renderer = Analyzer(), Renderer(7)
        hits = []
        last = -1.
        for block in self.mix():
            f = analyzer.process(block)
            count = renderer.rhythm.count
            frame, _ = renderer.render(f, DEFAULTS)
            levels = [sum(bytes.fromhex(quantize(c, 2)[1:])) for c in frame]
            if renderer.rhythm.count != count and f["dense"]:
                self.assertTrue(f["drum"])
                self.assertGreaterEqual(f["time"] - last, .359)
                last = f["time"]
                if not f["strong_bass"]:
                    self.assertTrue(f["bass_accent"])
                    hits.append(last)
                self.assertEqual(levels.count(5), 4)
                self.assertEqual(levels.count(3), 8)
            if last > 0 and f["time"] - last >= .24:
                self.assertEqual(set(levels), {3})
        self.assertGreaterEqual(len(hits), 8)

    def test_dense_steady_tone_cannot_trigger_periodic_pulses(self):
        analyzer, renderer = Analyzer(), Renderer(7)
        dense_frames = 0
        for block in self.mix(kicks=False):
            f = analyzer.process(block)
            frame, _ = renderer.render(f, DEFAULTS)
            if f["dense"]:
                dense_frames += 1
                # The isolated start of the tone can leave a fading tail.
                # Verify the actual LED levels, including that tail.
                levels = {sum(bytes.fromhex(quantize(c, 2)[1:])) for c in frame}
                self.assertEqual(levels, {3})
        self.assertLessEqual(renderer.rhythm.count, 1)
        self.assertGreater(dense_frames, 100)

    def test_color_only_ignores_masked_kicks(self):
        analyzer, renderer = Analyzer(), Renderer(7)
        for block in self.mix():
            frame, _ = renderer.render(analyzer.process(block), settings({"blink": "Только цвет"}))
            self.assertTrue(all(max(c) == .58 for c in frame))
        self.assertEqual(renderer.rhythm.count, 0)
