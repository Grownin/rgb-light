"""Optional room colours on an already-approved 200-pixel spatial payload.

The user-observed pair is preferred. Other colours may swap green and blue
in place, a digital approximation, not a physically verified shade. Optical
brightness is not inferred from the unchanged digital RGB sum and peak. No time state,
external I/O, scheduling, geometry generation, or changes to transport.
"""
from itertools import groupby
from math import isfinite
import re

from original_composition import _instrument_protected

LEDS = 200
BLUE, TURQUOISE = "#010102", "#010201"
_PAIR = {BLUE, TURQUOISE}
_PIXEL = re.compile(r"#[0-9a-f]{6}")


def _valid_boundaries(b):
    return (isinstance(b, (tuple, list)) and len(b) == 3 and
            all(type(n) is int for n in b) and 0 < b[0] < b[1] < b[2] == LEDS)


def _mode(f):
    """Choose only from verified, sustained C-derived role information."""
    layers = f.get("instrument_layers")
    if not isinstance(layers, dict):
        return None, None

    def active(role, minimum):
        layer = layers.get(role)
        if not isinstance(layer, dict) or layer.get("active") is not True:
            return False
        n = layer.get("body")
        return type(n) in (int, float) and isfinite(n) and minimum <= n <= 1

    entries = f.get("instrument_entrances", ())
    entries = entries if isinstance(entries, (tuple, list)) else ()
    cues = {(e.get("role"), e.get("kind")) for e in entries
            if isinstance(e, dict) and e.get("role") in ("other", "voice", "bass")
            and e.get("kind") in ("entry", "lift")}
    if active("voice", .30) and active("other", .30):
        return "room-dialogue", (BLUE, TURQUOISE, BLUE)
    if active("other", .30) and (("other", "entry") in cues or ("other", "lift") in cues):
        return "room-rise", (BLUE, None, TURQUOISE)
    if active("other", .38) and f.get("ai_section") in ("intro", "bridge", "outro", "inst"):
        return "room-canopy", (BLUE, BLUE, TURQUOISE)
    return None, None


def compose_room(pixels, features, boundaries, *, enabled=False,
                 spatial_approved=False, protected=True):
    """Return (pixels, None) unless useful, then (new pixels, pattern id).

    Boundaries are inclusive 1-based cumulative ends, e.g. (47,111,200).
    Whole existing runs only. Runs touching two areas are assigned only if
    at least two thirds fit one area. A new or split run is impossible.
    """
    original = tuple(pixels)
    if (enabled is not True or spatial_approved is not True or protected is not False
            or len(original) != LEDS or not _valid_boundaries(boundaries)
            or not isinstance(features, dict)
            or any(not isinstance(p, str) or not _PIXEL.fullmatch(p) for p in original)
            or len(set(original)) < 2
            or _instrument_protected(features)
            or any(features.get(k) for k in ("percussion", "weak_percussion", "ai_crest"))):
        return original, None
    mode, palette = _mode(features)
    if not mode:
        return original, None

    out, start = [], 0
    limits = tuple(zip((0, *boundaries[:2]), boundaries))
    mapped = set()
    derived = False
    for color, run in groupby(original):
        end = start + sum(1 for _ in run)
        count = end - start
        overlaps = tuple(max(0, min(end, b) - max(start, a)) for a, b in limits)
        area = max(range(3), key=overlaps.__getitem__)
        target = palette[area]
        if target and overlaps[area] * 3 >= count * 2:
            r, g, b = bytes.fromhex(color[1:])
            if color in _PAIR:
                mapped.add(target)
                color = target
            elif g != b:
                mapped.add(target)
                if (g > b) != (target == TURQUOISE):
                    color = "#" + bytes((r, b, g)).hex()
                    derived = True
        out.extend([color] * count)
        start = end
    result = tuple(out)
    if result == original or len(mapped) < 2:
        return original, None
    return result, mode + "-derived" if derived else mode
