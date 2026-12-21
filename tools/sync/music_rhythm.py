"""Latch colours on musical events, independently of the animated scene clock."""
import colorsys
import math
from collections import deque
from statistics import median

from music_engine import DT

ZONES = 12
FLASH_INTERVAL = .36
BLACK = (0., 0., 0.)


class Rhythm:
    def __init__(self):
        self.beats = deque(maxlen=6)
        self.last_hit = -10.
        self.last_note = -10.
        self.group = 0
        self.frames = None
        self.release = False
        self.count = 0
        self.dense_hit = False
        self.whole = False
        self.pulse = "normal"
        self.release_time = .12
        self.heat = 0.
        self.info = {}
        self.mode = None
        self.ambient_step = 0
        self.center = .77
        self.warm = self.edge = 0.
        self.halos = [0.] * ZONES
        self.brightness = [.58] * ZONES
        self.drift = 0.
        self.hues = [None] * ZONES
        self.contrast_at = -10.
        self.contrast_zone = 0

    def predict(self, f, ahead):
        """Forecast at most one beat, only after four consistent intervals."""
        now = f["time"]
        if f["drum"]:
            self.beats.append(now)
        if len(self.beats) < 5 or ahead <= 0 or f["drum"]:
            return False
        times = list(self.beats)[-5:]
        periods = [b-a for a,b in zip(times, times[1:])]
        period = median(periods)
        if period > 1.1 or max(abs(delta-period) for delta in periods) > .065:
            return False
        until = times[-1] + (times[-1]-times[0])/4 - now
        return 0 < until <= min(ahead, period*.60) and f["envelope"] > .012

    def apply(self, frame, f, cfg, transport=0.):
        mode = cfg["blink"]
        now = f["time"]
        if self.mode != mode or self.frames is None:
            self.frames = list(frame)
            self.mode = mode
            self.last_hit = -10.
            self.beats.clear()
            self.halos = [0.] * ZONES
            self.brightness = [.58] * ZONES
            self.release = False
        self.heat += (.34 if f["heat"] > self.heat else .09) * (f["heat"] - self.heat)
        red = min(1., self.heat * cfg["red"] / 75) * cfg["saturation"] / 100
        # The capture hop adds ~20 ms on average. A manual negative offset
        # advances a regular beat further. Positive delay is applied by Sync.
        ahead = max(0., -cfg["offset"] / 1000) + min(.24, transport + .020)
        soft = mode in ("Мягкий ритм", "Только цвет")
        if soft:
            # Never fire on the tempo clock alone, even with a slow adapter.
            predicted = False
            percussion = f["drum"] and (f["strong_bass"] or f["bass_accent"])
            trigger = (mode == "Мягкий ритм" and (percussion or f["impact"])
                       and not f["modulation"] and f["structure"] not in ("quiet", "breakdown"))
        else:
            predicted = False if f.get("mapped") else self.predict(f, ahead)
            trigger = f["drum"] or predicted
        if mode == "Плавно":
            self.info = dict(hit=0, heat=0., lit=False, predicted=False)
            return frame
        hit = trigger and now - self.last_hit >= FLASH_INTERVAL - 1e-6
        if hit:
            self.last_hit = now
            self.count += 1
            self.release = True
        age = now - self.last_hit
        self.info = dict(hit=self.count, heat=round(red, 3), lit=age < .16 - 1e-6,
                         predicted=predicted and hit)
        if soft:
            return self.soft(frame, f, cfg, hit, red)
        full = mode == "Вся лента"
        if hit:
            # Three interleaved groups. Only the currently armed group changes
            # on a kick. Other groups retain the exact RGB tuple from before.
            for i, color in enumerate(frame):
                if full or i % 3 == self.group:
                    self.frames[i] = self.tint(color, i, red, 1.)
        elif self.release and age >= .16 - 1e-6:
            self.release = False
            self.group = (self.group + 1) % 3
            for i, color in enumerate(self.frames):
                if full or i % 3 == self.group:
                    self.frames[i] = BLACK
                elif i % 3 == (self.group - 1) % 3:
                    self.frames[i] = tuple(x * .57 for x in color)
        elif self.last_hit < 0 and now < .16:
            self.frames = list(frame)
        elif age > .84:
            # Without percussion, let the underlying scene return in stages.
            step = int(now / .16)
            if step != self.ambient_step:
                self.ambient_step = step
                for i, color in enumerate(frame):
                    if i % 3 == step % 3:
                        self.frames[i] = self.tint(color, i, red, max(color))
        elif not full and age >= .24 and f["melody_onset"] and now - self.last_note > .32:
            # Melody can recolour the older, lit group without filling
            # the dark spaces reserved for the next attack.
            self.last_note = now
            for i in range((self.group + 1) % 3, ZONES, 3):
                self.frames[i] = self.tint(frame[i], i, red, .65)
        return list(self.frames)

    def soft(self, frame, f, cfg, hit, red):
        """Constant background level, with a short lift only on a confirmed kick."""
        now = f["time"]
        if hit:
            self.whole = f.get("whole",False)
            self.pulse = f.get("pilot_style","normal")
            self.release_time = .48 if f.get("next_kick",0)>125 else .14
            self.dense_hit = f["dense"] or f["impact"]
            self.group = (self.group + 1) % 3
            for i in range(self.group, ZONES, 3):
                self.halos[i] = 1.
            if red > .72 and now - self.contrast_at >= 9.:
                self.contrast_at = now
                self.contrast_zone = (self.contrast_zone + 5) % ZONES
        silent = f["rms"] < .001
        calm = now - self.last_hit > 1.0
        if not silent:
            self.drift += DT
        if calm:
            red = 0.
        # Keep the hue independent of the beat phase. Drift toward crimson
        # on sustained loud passages and ease back to the cool palette.
        # Disregard ordinary fluctuations around the local loudness floor.
        peak = min(1., max(0., (red - .28) / .63))
        self.warm += (.16 if peak > self.warm else .08) * (peak - self.warm)
        # The warm end responds sooner than the centre to short crescendos.
        self.edge += max(-.05, min(.08, (peak-self.edge)*.32))
        music = f["tonic"] / 12 if cfg["hue"] == "Тональность" and f["tonic"] is not None else self.drift/47
        target = .64 + .12 * math.sin(music * math.tau + self.drift * .07)
        target += (1.01 - target) * min(1., 1.48 * self.warm)
        if not silent:
            step = .00032 if calm else .0028
            self.center += max(-step, min(step if calm else .006, .06 * (target - self.center)))
        # A two-zone red accent is reserved for unusually strong peaks.
        age = now - self.contrast_at
        accent = math.sin(math.pi * age/1.2)**2 if age < 1.2 else 0.
        self.info["contrast"] = bool(accent)
        self.info["heat"] = round(self.warm, 3)
        # Leave the transport free after one decay update so the next
        # attack won't sit behind a purely decorative transaction.
        self.info["hold"] = .28 - 1e-6 <= now - self.last_hit < .64
        if f.get("mapped"):
            # Leave a free BLE slot before the next kick, but always send the
            # return to baseline even when two drum hits are close together.
            self.info["hold"] = now-self.last_hit>=.30 and f["next_kick"]<=26 and now-self.last_hit>=self.release_time+.08
            if f.get("detail",0)>.4 and f["next_kick"]>20:
                self.info["hold"] = False
            self.info["pilot_pulse"] = cfg["blink"]=="Мягкий ритм"
            self.info["whole"] = self.whole and self.info["lit"]
        result = []
        for i, rgb in enumerate(frame):
            x = i / (ZONES-1)
            # Shared RGB budget is invariant outside an attack. At 2% even
            # a tiny oscillator can otherwise toggle a whole channel step.
            lift = self.halos[i]
            self.halos[i] *= math.exp(-DT/.19)
            if self.halos[i] < .04:
                self.halos[i] = 0.
            self.brightness[i] = .58 + .32 * lift
            if self.dense_hit and i % 3 == self.group:
                # Hold the crest for two audio hops so it survives rounding
                # and a busy adapter. Return to baseline before the next hit.
                decay = max(0., (now - self.last_hit - .08) / .16)
                self.brightness[i] = .58 + .42 * max(0., 1. - decay)
            if f.get("mapped") and cfg["blink"]=="Мягкий ритм":
                age = now-self.last_hit
                if f.get("pilot_style")=="dip":
                    # One negative envelope. No positive attack or rebound.
                    fall = min(1.,max(0.,(age-.10)/self.release_time))
                    ease = fall*fall*(3-2*fall)
                    self.brightness[i] = .26 + .54*ease if self.pulse=="dip" else .80
                else:
                    strong = self.pulse=="strong"
                    active = self.whole or i%(6 if strong else 3)!=self.group
                    fall = min(1.,max(0.,(age-.08)/(.16 if strong else .12)))
                    base = .42 if f.get("pilot_style")=="strong" else .58
                    self.brightness[i] = base + ((1-base)*(1-fall) if active else 0.)
            if cfg["palette"] == "По сцене":
                hue = self.center + .21*(x-.5) + .013*math.sin(self.drift*.16 + x*5.)
                hue += (.995 - hue) * x**2 * self.edge
                if (i-self.contrast_zone) % ZONES < 2:
                    hue += (.99-hue) * accent * cfg["red"]/100
            else:
                hue = colorsys.rgb_to_hsv(*self.tint(rgb, i, red * accent, 1.))[0]
            previous = self.hues[i]
            if previous is not None:
                delta = (hue - previous + .5) % 1 - .5
                limit = 0. if silent else (.00045 if calm else .012)
                hue = previous + max(-limit, min(limit, delta))
            self.hues[i] = hue % 1
            result.append(colorsys.hsv_to_rgb(hue % 1, cfg["saturation"]/100, self.brightness[i]))
        return result

    @staticmethod
    def tint(color, i, red, intensity):
        # Even zones turn crimson, the others preserve the scene palette.
        # Interpolating hue avoids grey when mixing cyan with red.
        hue, saturation, _ = colorsys.rgb_to_hsv(*color)
        if i % 2 == 0 and saturation > .01:
            weight = min(1., red ** 1.7 * 1.5)
            hue = (hue + ((.985 - hue + .5) % 1 - .5) * weight) % 1
            saturation += (1. - saturation) * weight
        return colorsys.hsv_to_rgb(hue, saturation, intensity)
