"""Independent cues from local C stem envelopes and legacy mix features.

Time is integral centiseconds. Nothing here reads audio, schedules a send, or
identifies a voice pitch, chord name, guitar, synth, or wind instrument.
"""
from bisect import bisect_right
from dataclasses import dataclass


ROLES = ("voice", "bass", "drums", "other")
_SKIP_SECTIONS = frozenset(("start", "end", "silence", "break", "breakdown", "quiet", "drop", "outro"))
_PRIORITY = dict(part=0, other=1, other_lift=2, bass=3, bass_lift=3,
                 drums=4, voice=5, voice_lift=5)


@dataclass(frozen=True, slots=True)
class Cue:
    tick: int
    stop: int
    role: str
    kind: str

    @property
    def label(self):
        return self.role + "_lift" if self.kind == "lift" else self.role

    def public(self):
        return {"role": self.role, "kind": self.kind, "time_ms": self.tick * 10,
                "until_ms": self.stop * 10}


def _mean(values):
    return sum(values) / len(values) if values else 0.


def _chroma(rows):
    useful = [r for r in rows if len(r) >= 14 and r[-1] >= 135]
    if len(useful) < max(4, (len(rows) + 1) // 2):
        return None
    tones = [sum(r[k] for r in useful) for k in range(12)]
    total = sum(tones)
    return [x / total for x in tones] if total else None


def _spectral(frames, stems, chroma):
    """One-second mix brightness and a reliable change of pitch-class mix.

    For the harmony cue compare two adjacent two-second aggregates, not
    an FFT note guess. Sparse or low-confidence chroma produces no cue.
    """
    rows = []
    stop = min(len(frames), len(stems))
    for i in range(0, stop, 50):
        chunk = frames[i:min(stop, i + 50)]
        low = sum(r[4] + r[5] for r in chunk)
        high = sum(r[6] + r[7] for r in chunk)
        balance = high / max(1, low + high)
        centroid = sum(r[1] for r in chunk) / (len(chunk) * 255)
        voice = sum(r[0] for r in stems[i:i + len(chunk)]) / (len(chunk) * 255)
        rows.append((balance, centroid, voice))
    spectrum = []
    centers = [.58 * h + .42 * min(1., 2.5 * c) for h, c, _ in rows]
    ordered = sorted(centers)
    if not ordered:
        return ()
    q10 = ordered[int(.1 * (len(ordered) - 1))]
    q90 = ordered[int(.9 * (len(ordered) - 1))]
    for i, (high, centroid, _) in enumerate(rows):
        a, b = max(0, i - 1), i + 2
        z = _mean(centers[a:b])
        voice = _mean([r[2] for r in rows[a:b]])
        relative = max(0., min(1., (z - q10) / max(.12, q90 - q10)))
        warm = min(1., .48 * z + .52 * relative + .14 * voice)
        j = 5 * i  # original chroma rows are 200 ms
        before, after = _chroma(chroma[max(0, j - 10):j]), _chroma(chroma[j:j + 10])
        change = .5 * sum(abs(x - y) for x, y in zip(before, after)) if before and after else None
        spectrum.append((round(warm, 3), round(high, 3), round(centroid, 3),
                         round(change, 3) if change is not None else None))
    return tuple(spectrum)


class LayerEntries:
    """Cache a state and a timestamped, possibly concurrent cue for each stem.

    An entry needs two loud half-second blocks after a quiet lead-in. A lift
    is a strong, sustained step inside an existing stem. No shared hold-off
    between different roles, and no rewriting a role onto an earlier time.
    The small legacy 'events/at' view is retained for single-label callers.
    """
    def __init__(self, rows, segments, *, frames=(), chroma=()):
        self.rows = rows
        self.end = int(segments[-1][1]) if segments else len(rows) * 2
        self.blocks = []
        self.levels = ()
        self.cues = ()
        self.events = []
        self.starts = []
        self._by_role = {}
        self.spectrum = ()
        if not rows or self.end <= 0:
            return
        levels = [tuple(sum(r[k] for r in rows[i:i + 25]) / (255 * len(rows[i:i + 25]))
                        for k in range(4)) for i in range(0, len(rows), 25)]
        self.levels = tuple(levels)
        self.blocks = [[False] * len(ROLES) for _ in levels]
        candidates = []

        def record(tick, role, kind, duration):
            if 0 <= tick < self.end:
                candidates.append(Cue(tick, min(self.end, tick + duration), role, kind))

        for k, role in enumerate(ROLES):
            col = [b[k] for b in levels]
            ordered = sorted(col)
            ref = ordered[int(.9 * (len(ordered) - 1))]
            if ref < .085:
                continue
            hi, lo = max(.075, .38 * ref), max(.035, .20 * ref)
            active = False
            for i, value in enumerate(col):
                past = col[max(0, i - 4):i]
                if active and len(past) == 4 and max(past) < lo:
                    active = False   # Check today's block for a return now.
                if (not active and i + 1 < len(col) and min(value, col[i + 1]) >= hi
                        and (not past or max(past) < hi)):
                    active = True
                    record(i * 50, role, "entry", 350)
                self.blocks[i][k] = active
            if role not in ("other", "voice", "bass"):
                continue
            last_lift = -100
            for i in range(4, len(col) - 2):
                # A lift is a step from a pre-existing layer, not a second
                # label on an onset. The prior block must have been active.
                before = _mean(col[i - 4:i])
                after = _mean(col[i:i + 3])
                if (i - last_lift >= 10 and all(self.blocks[j][k] for j in range(i - 4, i))
                        and before >= .06
                        and after >= max(.15, before + .12, before * 1.27)
                        and col[i] >= before + .07 and min(col[i:i + 3]) >= before + .065):
                    record(i * 50, role, "lift", 500)
                    last_lift = i

        previous = None
        for start, end, label in segments:
            if end <= start:
                continue
            if previous is not None and previous != label and label not in _SKIP_SECTIONS:
                record(start, "part", "section", 350)
            previous = label
        self.cues = tuple(sorted(candidates, key=lambda c: (c.tick, -_PRIORITY[c.label])))
        for role in (*ROLES, "part"):
            local = tuple(c for c in self.cues if c.role == role)
            self._by_role[role] = (tuple(c.tick for c in local), local)

        # Do not feed this one-label projection back into the per-role plan.
        # Legacy presentation still has a 5s filter; use the actual later
        # timestamp if a stronger label replaced its predecessor.
        picked = []
        for cue in self.cues:
            if picked and cue.tick - picked[-1].tick < 500:
                if cue.tick - picked[-1].tick <= 100 and _PRIORITY[cue.label] > _PRIORITY[picked[-1].label]:
                    picked[-1] = cue
                continue
            picked.append(cue)
        self.events = [(c.tick, c.label) for c in picked]
        self.starts = [t for t, _ in self.events]
        self.spectrum = _spectral(frames, rows, chroma)

    def at(self, tick):
        """Backward-compatible single label; sample() is the independent plan."""
        j = bisect_right(self.starts, tick) - 1
        if j < 0 or not 0 <= tick < self.end:
            return None
        t, label = self.events[j]
        return label if tick - t < (500 if label.endswith("_lift") else 350) else None

    def sample(self, tick):
        """Return four independent, JSON-safe roles and current real cues."""
        if type(tick) is not int or not 0 <= tick < self.end or not self.blocks:
            return {}, (), None
        i = min(tick // 2, len(self.rows) - 1)
        index = min(tick // 50, len(self.blocks) - 1)
        block = self.blocks[index]
        body = self.levels[max(0, index - 1):index + 2]
        row = self.rows[i]
        layers = {
            role: {"level": round(row[k] / 255, 3), "active": block[k],
                   "body": round(_mean([x[k] for x in body]), 3)}
            for k, role in enumerate(ROLES)
        }
        layers["bass"]["attack"] = round(row[4] / 255, 3)
        layers["drums"]["attack"] = round(row[5] / 255, 3)
        cues = []
        for starts, history in self._by_role.values():
            j = bisect_right(starts, tick) - 1
            if j >= 0 and history[j].tick <= tick < history[j].stop:
                cues.append(history[j])
        cues.sort(key=lambda c: (c.tick, -_PRIORITY[c.label]))
        spectral = None
        if self.spectrum:
            warmth, high, center, harmony = self.spectrum[min(tick // 100, len(self.spectrum) - 1)]
            spectral = dict(warmth=warmth, high_balance=high, centroid=center,
                            harmony_change=harmony)
        return layers, tuple(cues), spectral

    @staticmethod
    def leading(cues):
        if not cues:
            return None
        return max(cues, key=lambda c: (c.role != "part", c.kind == "lift",
                                        c.tick, _PRIORITY[c.label])).label
