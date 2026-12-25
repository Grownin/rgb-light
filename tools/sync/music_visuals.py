"""Independent audio layers, scene selection and bounded DIY colours."""
import colorsys
from dataclasses import dataclass
from typing import Callable
import math
import random

from music_engine import DT
from pilot_forms import NAMES
from neural_map import PREFIX
from music_follow import AUTO
from catalog_effects import MODES as CATALOG_MODES

from music_rhythm import FLASH_INTERVAL, ZONES, Rhythm
LIMIT = 3
LEDS = 200
SCHEMES = {"Аналоговая": (0, .12, .25), "Контраст": (0, .5, .58),
           "Триада": (0, 1/3, 2/3), "Спектр": (0, 1/3, 2/3, 1)}
GENRES = {
    "Электроника": ((1.3, 1.2, .85, 1.1), ("Волна", "Орбита", "Комета", "Пик")),
    "Рок": ((.85, 1.35, 1.1, 1.2), ("Зеркало", "Уровень", "Пик", "Пульс")),
    "Поп": ((1., 1., 1.2, .95), ("Орбита", "Волна", "Зеркало", "Пульс")),
    "Классика": ((.65, .8, 1.4, .75), ("Сияние", "Дыхание", "Волна", "Зеркало")),
    "Хип-хоп": ((1.6, 1.3, .85, .7), ("Пульс", "Комета", "Уровень", "Зеркало")),
}
POOLS = {"quiet": ("Дыхание", "Сияние"), "breakdown": ("Сияние", "Дыхание", "Зеркало"),
         "build": ("Комета", "Волна", "Орбита"), "drop": ("Пик", "Уровень", "Комета")}


def sine(x):
    return .5 + .5 * math.sin(math.tau * x)


# Each function returns light intensity and a coordinate in the layer's palette.
def pulse(f, x, t):
    return .2 + .6 * f["bass"] + .3 * f["beat"], x


def wave(f, x, t):
    return sine(t - abs(x * 2 - 1) * .85) ** 2 * (.4 + .6*f["mid"]), x


def comet(f, x, t):
    return math.exp(-6 * ((t - x) % 1)) * (.65 + .35*f["bass"]), (x - t) % 1


def sparks(f, x, t):
    return float(f["onset"] and round(x*(ZONES-1)) in f["stars"]) * (1 + f["high"]), x


def mirror(f, x, t):
    d = abs(2*x - 1)
    return max(0., 1 - abs(d - f["sub"]) * 2.4), d


def gradient(f, x, t):
    return .48 + .32*f["centroid"], (x * .94 + .22*t) % 1


def flash(f, x, t):
    return float(f["accent"]) * (1 + f["flux"]), x


def vu(f, x, t):
    return min(1., max(0., (f["level"] - x) * 8 + .4)), x


def drift(f, x, t):
    return .48 + .25 * f["mid"], .5 + .48 * math.sin(x * 4 + t * .39 + f["centroid"])


def peak(f, x, t):
    return 1.6 if f["accent"] and f["energy"] > .62 and f["drum"] else 0., x


def breath(f, x, t):
    return (.2 + .8*sine(f["time"]/5)) * (1 - f["envelope"]), x


@dataclass(frozen=True)
class Layer:
    draw: Callable
    attack: float = .11
    release: float = .34
    sensitivity: float = 1.
    direction: int = 1
    palette: str = ""  # empty inherits the scene palette


SCENES = {
    "Орбита": ("Спектр", .04, (Layer(gradient), Layer(comet, .06, .23), Layer(sparks, .04))),
    "Волна": ("Триада", .48, (Layer(wave), Layer(gradient), Layer(sparks, .04))),
    "Комета": ("Контраст", .78, (Layer(comet, .06, .28, 1.4, -1), Layer(drift), Layer(flash, .06, .48))),
    "Зеркало": ("Триада", .87, (Layer(mirror), Layer(pulse), Layer(gradient, direction=-1))),
    "Пульс": ("Контраст", .02, (Layer(pulse, .075), Layer(drift), Layer(sparks, .04))),
    "Уровень": ("Спектр", .35, (Layer(vu, .07, .28, 1.35), Layer(gradient), Layer(breath))),
    "Сияние": ("Триада", .53, (Layer(drift), Layer(wave, .23, .55, .8, -1), Layer(breath))),
    "Дыхание": ("Аналоговая", .68, (Layer(breath, .32, .5), Layer(drift, .25, .5))),
    "Пик": ("Спектр", .94, (Layer(peak, .065, .42), Layer(comet), Layer(gradient),
                           Layer(sparks, .045, .24, .8, -1, "Контраст"))),
}
DEFAULTS = dict(persistent_ack_timing=False,native_accent_beta=False,extra_smoothing=False,sync_lock_v2=False,instrument_reaction=False, primary_reaction=False, bass_wave=False, quiet_fade=False, calm_smooth=False, arrangement_6s=False, spatial_dwell=False, scheduler_v2=True, weak_percussion=False, room_effects=False, catalog_effect='off', color_separation=True, pilot="A · Импакт", mode="Авто", scene="Орбита", genre="Поп", palette="По сцене",
                hue="Тональность", sensitivity=50, diversity=65, speed=65,
                saturation=95, offset=0, blink="Мягкий ритм", red=80)
CHOICES = dict(catalog_effect=tuple(CATALOG_MODES), pilot=(DEFAULTS["pilot"], AUTO, *NAMES, *(PREFIX+n for n in NAMES)), blink=("Мягкий ритм", "Только цвет", "По зонам", "Вся лента", "Плавно"),
               mode=("Авто", "Фиксированная сцена", "Рандом"), scene=tuple(SCENES),
               genre=tuple(GENRES), palette=("По сцене", *SCHEMES), hue=("Тональность", "Время"))


def settings(data, previous=None, *, pilot_choices=None):
    if not isinstance(data, dict) or data.keys() - (DEFAULTS.keys() | {"history_ack_recording","optional_conflict_rank","same_wire_creative","strict_c_priority"}):
        raise ValueError("Неверные настройки музыки")
    for key, value in data.items():
        low, high = (-240, 480) if key == "offset" else (0, 100)
        if key in ("strict_c_priority","same_wire_creative","optional_conflict_rank","history_ack_recording","persistent_ack_timing","native_accent_beta","color_separation","scheduler_v2","weak_percussion","room_effects","instrument_reaction","primary_reaction","bass_wave","quiet_fade","calm_smooth","arrangement_6s","spatial_dwell","sync_lock_v2","extra_smoothing"):
            if type(value) is not bool:
                raise ValueError("Нужен переключатель: " + key)
        elif key in CHOICES:
            allowed = pilot_choices if key == "pilot" and pilot_choices is not None else CHOICES[key]
            if value not in allowed:
                raise ValueError("Нет такого варианта " + key)
        elif type(value) is not int or not low <= value <= high:
            raise ValueError("Вне диапазона " + key)
    return (previous or DEFAULTS) | data


class SceneDirector:
    def __init__(self, rng):
        self.rng = rng
        self.scene = None
        self.bars = 0.
        self.jitter = 0.
        self.reverse = 1
        self.previous_genre = self.structure = None

    def choose(self, f, cfg, manual=False):
        self.bars += DT * (f["tempo"] or f["melody_tempo"] or 120) / 240
        genre, mode = cfg["genre"], cfg["mode"]
        group = GENRES[genre][1]
        diversity = cfg["diversity"] / 100
        bars = 16 - .08 * cfg["speed"]
        if mode == "Авто" and self.structure != f["structure"]:
            bars = max(8, bars - 2)
        if mode == "Фиксированная сцена" and not manual:
            name = cfg["scene"]
        elif manual:
            # Next can arrive before the first rendered frame.
            current = cfg["scene"] if mode == "Фиксированная сцена" else self.scene
            name = self.rng.choice([s for s in SCENES if s != current])
        elif self.scene and self.bars < bars and genre == self.previous_genre:
            return self.scene
        else:
            pool = group if mode == "Рандом" or not self.scene else POOLS.get(f["structure"], group)
            if genre == "Классика":
                pool = tuple(s for s in pool if s in group) or group
            choices = [s for s in pool if s != self.scene]
            preferred = [s for s in choices if s in group]
            picks = preferred or choices
            if mode == "Рандом" or self.rng.random() < diversity:
                name = self.rng.choice(choices + preferred)
            else:
                name = picks[0]
        self.previous_genre = genre
        if name != self.scene:
            self.scene, self.bars = name, 0.
            self.structure = f["structure"]
            self.jitter = self.rng.uniform(-.14, .14) * diversity
            self.reverse = -1 if self.rng.random() < .5 * diversity else 1
        return name


def hue_at(scheme, pos):
    stops = SCHEMES[scheme]
    coord = pos * (len(stops) - 1)
    i = min(len(stops)-2, int(coord))
    return stops[i] + (coord - i) * (stops[i+1] - stops[i])


def quantize(rgb, brightness):
    """Allocate the shared per-pixel RGB budget by largest remainder."""
    if type(brightness) is not int or not 1 <= brightness <= LIMIT:
        raise ValueError("Неверная яркость")
    total = sum(rgb)
    if total <= 0:
        return "#000000"
    units = round((255 * brightness // 100) * min(1., max(rgb)))
    raw = [v * units / total for v in rgb]
    out = list(map(int, raw))
    for i in sorted(range(3), key=lambda i: out[i] - raw[i])[:units - sum(out)]:
        out[i] += 1
    return "#" + bytes(out).hex()


def expand(zones):
    return [zones[i * len(zones) // LEDS] for i in range(LEDS)]


class Renderer:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.director = SceneDirector(self.rng)
        self.rhythm = Rhythm()
        self.levels = {}
        self.frame = [(0., 0., 0.)] * ZONES
        self.start = self.frame
        self.fade = self.motion = self.anchor = 0.
        self.last_flash = -10
        self.stars = ()
        self.last_phase = 0.
        self.melody_light = 0.

    def render(self, features, cfg, manual=False, transport=0.):
        f = features.copy()
        before = self.director.scene
        scene = self.director.choose(f, cfg, manual)
        if scene != before:
            self.levels.clear()
            self.fade = 0. if before else .65
            self.start = self.frame
        scheme, base, layers = SCENES[scene]
        weights = GENRES[cfg["genre"]][0]
        bands = [min(1., a*b) for a, b in zip(f["bands"], weights)]
        bpm = f["tempo"] or f["melody_tempo"]
        lead = max(0, -cfg["offset"]) * .001
        phase = (f["phase"] if f["tempo"] else f["melody_phase"])
        phase = (phase + lead * bpm/60) % 1
        predicted = bool(bpm and lead and phase < self.last_phase)
        self.last_phase = phase
        f.update(sub=bands[0], bass=max(bands[:2]), mid=bands[2], high=bands[3],
                 beat=float(predicted if bpm and lead else f["drum"]),
                 level=.65*max(bands) + .35*f["envelope"])
        f["accent"] = f["onset"] and f["flux"] > .20 and f["time"] - self.last_flash >= FLASH_INTERVAL
        if f["accent"]:
            self.last_flash = f["time"]
        if f["onset"]:
            self.stars = self.rng.sample(range(ZONES), 3)
        f["stars"] = self.stars
        quiet = f["structure"] == "quiet"
        speed = (.10 if quiet else (bpm or 105)/240) * (1 + self.director.jitter)
        self.motion += DT * speed
        self.melody_light = 1. if f["melody_onset"] else self.melody_light * .89
        target = f["time"] * .022
        if cfg["hue"] == "Тональность" and f["tonic"] is not None:
            target = f["tonic"]/12 + .055*math.sin(f["time"]*.34)
        self.anchor += ((target - self.anchor + .5) % 1 - .5) * .055
        origin = base + self.anchor + self.director.jitter + .065 * self.melody_light
        self.fade = min(1., self.fade + DT/1.2)
        blend = self.fade**2 * (3 - 2*self.fade)
        current = []
        for i in range(ZONES):
            x = i / (ZONES-1)
            if scene == "Зеркало":
                x = abs(2*x - 1)
            light = [0., 0., 0.]
            for layer in layers:
                direction = layer.direction * self.director.reverse
                t = self.motion + lead * speed
                pos = x if direction > 0 else 1-x
                strength, pos = layer.draw(f, pos, t * direction if layer.draw == wave else t)
                key = (layer.draw, i)
                old = self.levels.get(key, 0.)
                goal = strength * layer.sensitivity
                tau = layer.attack if goal > old else layer.release
                value = old + (goal - old) * (1 - math.exp(-DT/tau))
                self.levels[key] = value
                palette = cfg["palette"] if cfg["palette"] != "По сцене" else layer.palette or scheme
                hue = (origin + hue_at(palette, pos)) % 1.
                for c, part in enumerate(colorsys.hsv_to_rgb(hue, cfg["saturation"]/100, 1.)):
                    light[c] += value * part
            # Gentle breathing remains available during the scene lockout.
            intensity = (.24 + .32*sine(f["time"]/5) if quiet else
                         min(1., .24 + .48 * max(light) + .14 * f["level"]))
            gain = intensity / max(.05, max(light))
            # Smooth both palette changes and transients before quantization.
            current.append(tuple(old + .30 * ((1-blend)*a + blend*b*gain - old)
                                 for old, a, b in zip(self.frame[i], self.start[i], light)))
        self.frame = current
        return self.rhythm.apply(current, f, cfg, transport), scene
