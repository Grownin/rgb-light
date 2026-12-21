"""Offline file test. No playback, network or BLE. Uses local ffmpeg only."""
import argparse
from array import array
from collections import Counter
from colorsys import rgb_to_hsv
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

from engine import FRAME_INTERVAL
from music_engine import Analyzer, HOP, DT, RATE
from music_visuals import Renderer, DEFAULTS, quantize, expand, GENRES


def blocks(path):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path.resolve()), "-map", "0:a:0",
           "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        while len(block := proc.stdout.read(HOP * 2)) == HOP * 2:
            pcm = array("h", block)
            if sys.byteorder != "little":
                pcm.byteswap()
            yield pcm
        if proc.wait():
            raise RuntimeError(f"ffmpeg не прочитал {path.name}")


def measure(path, genre):
    cfg = DEFAULTS | {"genre": genre}
    analyzer, renderer = Analyzer(), Renderer(seed=7)
    durations, counts, tempos, scenes = [], [], [], []
    structures, colors = Counter(), set()
    hues, attacks, switched = [], [], []
    previous = None
    contrasts = 0
    prev_contrast = False
    levels = []
    blackouts = 0
    hit = 0
    deadline = 0.
    cpu = time.process_time()
    for pcm in blocks(path):
        start = time.perf_counter()
        f = analyzer.process(pcm)
        rgb, scene = renderer.render(f, cfg)
        info = renderer.rhythm.info
        if info.get("contrast") and not prev_contrast:
            contrasts += 1
        prev_contrast = info.get("contrast")
        if f["time"] >= deadline and not info.get("hold"):
            zones = [quantize(c, 2) for c in rgb]
            pixels = expand(zones)
            if previous is not None and previous != zones:
                switched.append(sum(a != b for a,b in zip(previous,zones)))
                blackouts += sum(a != "#000000" and b == "#000000" for a,b in zip(previous,zones))
            levels.append((analyzer.fast, sum(sum(bytes.fromhex(z[1:])) for z in zones)))
            previous = zones
            if renderer.rhythm.count != hit:
                hit = renderer.rhythm.count
                colors_on_hit = [bytes.fromhex(z[1:]) for z in zones]
                reds = sum(r > max(g,b)*1.5 for r,g,b in colors_on_hit)
                attacks.append((analyzer.fast,reds))

            counts.append(len(set(pixels) - {"#000000"}))
            palette = [rgb_to_hsv(*bytes.fromhex(p[1:])) for p in set(pixels)]
            hues.append(len({round(h * 24) % 24 for h, s, v in palette if s > .1}))
            colors.update(pixels)
            deadline = f["time"] + FRAME_INTERVAL
        durations.append((time.perf_counter() - start) * 1000)
        if f["tempo"]:
            tempos.append(f["tempo"])
        structures[f["structure"]] += 1
        if not scenes or scene != scenes[-1][1]:
            scenes.append((round(f["time"], 1), scene, f["structure"]))
    elapsed = time.process_time() - cpu
    if not durations:
        raise ValueError("Слишком короткий файл")
    seconds = len(durations) * DT
    attacks.sort(key=lambda item: item[0])
    q = max(1, len(attacks)//4)

    def mean_red(group):
        return round(sum(r for _,r in group) / len(group), 2) if group else None

    levels.sort(key=lambda pair: pair[0])
    m = max(1, len(levels)//4)

    def mean_light(group):
        return round(sum(v for _,v in group) / len(group) / 60 * 100)

    return dict(file=path.name, contrast=contrasts, soft=mean_light(levels[:m]),
                strong=mean_light(levels[-m:]), hits=hit, off=blackouts,
                changed=median(switched) if switched else 0,
                quiet_red=mean_red(attacks[:q]), loud_red=mean_red(attacks[-q:]), seconds=round(seconds, 2), genre=genre,
                ms_median=round(median(durations), 2), ms_p95=round(sorted(durations)[int(.95*len(durations))], 2),
                cpu_percent=round(100 * elapsed / seconds, 2), median_bpm=median(tempos) if tempos else None,
                states={k: round(v*DT, 1) for k, v in structures.items()},
                scenes=scenes, colors_median=median(counts), colors_max=max(counts),
                colors_total=len(colors - {"#000000"}), hue_median=median(hues), hue_max=max(hues))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--genre", choices=GENRES, default=DEFAULTS["genre"])
    args = parser.parse_args()
    for path in args.files:
        print(json.dumps(measure(path, args.genre), ensure_ascii=False), flush=True)
