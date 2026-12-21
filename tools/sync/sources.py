"""Local capture for Glowmote. Samples and frames stay in memory."""
from array import array
from colorsys import hsv_to_rgb
import json
import math
import os
import re
import select
import subprocess as sp
import sys
import time


def outputs():
    """Return connected Hyprland monitors, focused first."""
    try:
        data = json.loads(sp.check_output(["hyprctl", "monitors", "-j"],
                                          timeout=2, stderr=sp.DEVNULL))
        return [m["name"] for m in sorted(data, key=lambda m: not m.get("focused"))
                if not m.get("disabled") and m.get("name")]
    except (OSError, sp.SubprocessError, ValueError, TypeError, AttributeError):
        return []


def frame_color(ppm):
    # Headers produced by grim. Consume exactly one separator after maxval:
    # the first pixel can itself be a space, newline, etc.
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", ppm)
    if not header:
        raise ValueError("grim не вернул кадр PPM")
    count = int(header[1]) * int(header[2])
    pixels = ppm[header.end():]
    if not count or len(pixels) != 3 * count:
        raise ValueError("Неполный кадр экрана")
    # Ignore black letterboxing. Favour saturated pixels over grey subtitles.
    sums = [0, 0, 0]
    total = active = 0
    for r, g, b in zip(pixels[0::3], pixels[1::3], pixels[2::3]):
        hi = max(r, g, b)
        if hi < 15:
            continue
        weight = 20 + hi - min(r, g, b)
        sums[0] += weight * r
        sums[1] += weight * g
        sums[2] += weight * b
        total += weight
        active += 1
    if not total:
        return (0, 0, 0)
    gain = min(1, active / (count * .2))
    return tuple(round(v * gain / total) for v in sums)


def screen(stop, output):
    if not output:
        raise RuntimeError("Не выбран монитор Hyprland")
    while not stop.is_set():
        started = time.monotonic()
        shot = sp.run(["grim", "-t", "ppm", "-s", "0.04", "-o", output, "-"],
                      capture_output=True, timeout=3, check=False)
        if shot.returncode:
            raise RuntimeError("Нет кадра от grim. Проверьте монитор и сеанс Hyprland.")
        yield frame_color(shot.stdout)
        stop.wait(max(0, .2 - (time.monotonic() - started)))


class Spectrum:
    """Three smoothed audio bands: bass, mids and treble."""
    def __init__(self):
        self.low = 0.0
        self.mid = 0.0
        self.envelope = [0.04, 0.04, 0.04]

    def bands(self, pcm):
        samples = array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        if not samples:
            raise ValueError("Пустой блок аудио")
        square = [0.0, 0.0, 0.0]
        for sample in samples:
            value = sample / 32768
            self.low += .045 * (value - self.low)
            self.mid += .20 * (value - self.mid)
            components = (self.low, self.mid - self.low, value - self.mid)
            for i, component in enumerate(components):
                square[i] += component * component
        result = []
        for i, total in enumerate(square):
            rms = math.sqrt(total / len(samples))
            self.envelope[i] = max(.018, self.envelope[i] * .975, rms)
            value = 0.0 if rms < .001 else min(1.0, rms / self.envelope[i])
            result.append(value)
        return tuple(result)

def music(stop):
    spectrum = Spectrum()
    for chunk in capture(stop, 1600):
        yield spectrum.bands(chunk)


def live_audio(stop):
    from music_engine import HOP
    for chunk in capture(stop, 2 * HOP):
        samples = array("h", chunk)
        if sys.byteorder != "little":
            samples.byteswap()
        yield samples


def capture(stop, size):
    # Never use the default microphone if the monitor source is unavailable.
    args = ["parec", "--raw", "--device=@DEFAULT_MONITOR@", "--format=s16le",
            "--rate=8000", "--channels=1", "--latency-msec=60" if size == 1600 else "--latency-msec=30",
            "--process-time-msec=30" if size == 1600 else "--process-time-msec=15",
            "--client-name=RGB Light"]
    proc = sp.Popen(args, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
    buf = bytearray()
    last = time.monotonic()
    try:
        while not stop.is_set():
            if not select.select([proc.stdout], [], [], .15)[0]:
                if time.monotonic() - last > 4:
                    raise RuntimeError("Нет аудиоданных. Проверьте воспроизведение и PipeWire.")
                continue
            data = os.read(proc.stdout.fileno(), 32768)
            if not data:
                raise RuntimeError("Не удалось читать монитор выхода PipeWire через parec.")
            last = time.monotonic()
            buf.extend(data)
            # Drain complete hops. Discard old audio after an extended stall.
            blocks = len(buf) // size
            for i in range(max(0, blocks - 3), blocks):
                yield buf[i * size:(i + 1) * size]
            del buf[:blocks * size]
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except sp.TimeoutExpired:
                proc.kill()
        proc.wait()
        proc.stdout.close()
