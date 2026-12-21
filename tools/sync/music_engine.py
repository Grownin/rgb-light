"""Lightweight, dependency-free music feature extraction and RGB scene renderer."""
from collections import deque
import cmath
import math
from statistics import median

N = 1024
RATE = 8000
HOP = 320
DT = HOP / RATE
HANN = tuple(.5 - .5 * math.cos(2 * math.pi * i / (N - 1)) for i in range(N))
TWIDDLES = tuple(cmath.exp(-2j * math.pi * k / N) for k in range(N // 2))
BAND_RANGES = ((25, 65), (65, 180), (180, 1200), (1200, 3900))
NOTE_NAMES = ("C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B")


def _fft_plan():
    """Precompute the bit reversal and butterflies for a half-size FFT."""
    half = N // 2
    bits = (half - 1).bit_length()
    pairs = []
    for k in range(half):
        i = 2 * int(f"{k:0{bits}b}"[::-1], 2)
        pairs.append((i, HANN[i], HANN[i+1]))
    stages = []
    for power in range(1, bits + 1):
        size = 1 << power
        ops = []
        for start in range(0, half, size):
            for j in range(size // 2):
                i = start + j
                ops.append((i, i + size//2, TWIDDLES[j * N // size]))
        stages.append(ops)
    return pairs, stages


PAIRS, STAGES = _fft_plan()
SPLIT = tuple((.5 - .5j*w, .5 + .5j*w) for w in TWIDDLES)


def fft(samples):
    # Pack even and odd real samples together. Recover bins 0..N/2-1
    # from the half-size transform and its conjugate mirror.
    buf = [complex(samples[i]*a, samples[i+1]*b) for i, a, b in PAIRS]
    for stage in STAGES:
        for i, j, w in stage:
            even = buf[i]
            odd = buf[j] * w
            buf[i] = even + odd
            buf[j] = even - odd
    return [a*buf[k] + b*buf[-k].conjugate() for k, (a, b) in enumerate(SPLIT)]


PITCH = {k: round(69 + 12 * math.log2(k * RATE / N / 440)) % 12 for k in range(23, 193)}
BINS = tuple(slice(round(lo * N / RATE), round(hi * N / RATE)) for lo, hi in BAND_RANGES)


class BeatClock:
    """Adaptive attack detector with a separate interval clock per source."""
    def __init__(self):
        self.mean = .05
        self.last = -10
        self.intervals = deque(maxlen=12)
        self.bpm = 0

    def tick(self, now, strength, sensitivity):
        age = now - self.last
        event = age >= .24 and strength * sensitivity > max(.14, self.mean * 2.1)
        self.mean += .045 * (strength - self.mean)
        if age > 2:
            self.intervals.clear()
            self.bpm = 0
        if event:
            if .28 <= age <= 1.5:
                self.intervals.append(age)
            self.last = now
            if len(self.intervals) >= 3:
                center = median(self.intervals)
                regular = [i for i in self.intervals if abs(i - center) < center * .2]
                self.bpm = (round(60 * len(regular) / sum(regular))
                            if len(regular) > len(self.intervals) / 2 else 0)
        phase = ((now - self.last) * self.bpm / 60) % 1
        return event, self.bpm, phase


class BassBackground:
    """Distinguish new impacts from modulation of a sustained low note."""

    def __init__(self):
        self.spectrum = [0.] * 14
        self.upper = self.energy = self.stability = 0.

    def observe(self, bins, power, upper, dense, onset_age, bass, mean, prev, rms, share):
        # Compare with the previous bed before updating it. Cosine similarity
        # stays high when the same partials merely swell and recede.
        reference = math.sqrt(sum(x*x for x in self.spectrum))
        pairs = list(zip(self.spectrum, bins))
        similarity = sum(x*y for x, y in pairs) / max(.000001, power * reference)
        novelty = math.sqrt(sum(max(0., y - 1.10*x)**2 for x, y in pairs)) / max(.001, power)
        sustained = self.stability > .62 and reference > max(.032, .33*self.upper)
        surge = bass > max(.044, mean*1.53, rms*.47) and rms > max(.038, self.energy*1.36)
        sharp = bass > prev*1.21 or novelty > .32
        # An onset can precede the body of a kick by one or two hops.
        # A very distinct new low component also works during clock lockout.
        evidence = onset_age <= .081 or (share > .45 and novelty > .50 and bass > mean*1.9)
        impact = sustained and surge and sharp and evidence
        modulation = (sustained and not dense and reference > 1.9*self.upper
                      and not surge and novelty < .27 and similarity > .95)
        steady = reference > .012 and power > .012 and similarity > .94
        self.stability += .061 * (float(steady) - self.stability)
        self.upper += .05 * (upper - self.upper)
        self.energy += .10 * (rms - self.energy)
        self.spectrum = [.92*x + .08*y for x, y in pairs]
        return sustained, impact, modulation


class Analyzer:
    """40 ms PCM hops, 128 ms overlapping FFT. All clocks use sample time."""
    def __init__(self):
        self.samples = [0.] * N
        self.noise = [.001] * 4
        self.peak = [.025] * 4
        self.prev = [0.] * (N // 2)
        self.chroma = [0.] * 12
        self.key = [0.] * 12
        self.background = BassBackground()
        self.drums = BeatClock()
        self.melody = BeatClock()
        self.time = self.fast = self.slow = self.drop_until = 0.
        self.history = deque(maxlen=50)
        self.low = self.low_mean = self.prev_low = 0.
        self.bass_peak = .03
        self.loud_peak = 0.
        self.loud_history = deque(maxlen=150)
        self.loud_gate = .04
        self.drive = 0.
        self.high_mean = self.activity = 0.

    def process(self, pcm, sensitivity=1.):
        if len(pcm) != HOP:
            raise ValueError(f"Ожидается {HOP} отсчётов")
        self.time += DT
        block = [x / 32768 for x in pcm]
        self.samples = self.samples[HOP:] + block
        mags = [abs(v) * (4 / N) for v in fft(self.samples)]
        rises = [max(0., a - b) for a, b in zip(mags, self.prev)]
        self.prev = mags
        bands, attacks, levels = [], [], []
        for i, region in enumerate(BINS):
            power = math.sqrt(sum(m * m for m in mags[region]))
            levels.append(power)
            self.noise[i] += .012 * (min(power, self.peak[i]) - self.noise[i])
            self.peak[i] = max(power, .018, self.peak[i] * .986)
            gate = max(.001, min(self.noise[i], self.peak[i]) * .42)
            bands.append(min(1., sensitivity * max(0., power - gate) / (self.peak[i] - gate)))
            attacks.append(math.sqrt(sum(m * m for m in rises[region])) / self.peak[i]
                           if power > gate else 0.)
        total = sum(mags[2:])
        centroid = sum(k * m for k, m in enumerate(mags) if k >= 2) / max(.01, total) * 2 / N
        flux = min(1., sum(rises[2:]) / max(.03, total))
        # Tonal peaks only, reducing broadband percussion in the melody clock.
        pitch = [0.] * 12
        for k, note in PITCH.items():
            if mags[k] > .004 and mags[k-1] < mags[k] >= mags[k+1]:
                pitch[note] += mags[k] ** 2
        norm = sum(pitch)
        pitch = [x / (norm or 1) for x in pitch]
        change = sum(max(0., a - b) for a, b in zip(pitch, self.chroma))
        self.chroma = pitch
        self.key = [.987 * a + .013 * b for a, b in zip(self.key, pitch)]
        # Score major and minor triads with extra weight on the root.
        _, tonic, third = max((v + .68*self.key[(n+t)%12] + .55*self.key[(n+7)%12], n, t)
                              for n, v in enumerate(self.key) for t in (3, 4))
        key = NOTE_NAMES[tonic] + ("m" if third == 3 else "") if sum(self.key) > .01 else ""
        # Bins 4..17 span 31.25..132.81 Hz. Use the same low band for
        # percussive triggers and the sustained light envelope.
        bass_bins = mags[4:18]
        bass_power = math.sqrt(sum(v*v for v in bass_bins))
        self.bass_peak = max(.018, bass_power, self.bass_peak * .985)
        # Reject spectral leakage from a much stronger out-of-band partial.
        share = max(bass_bins) / max(.001, max(mags))
        level = min(1., sensitivity * bass_power / self.bass_peak) * min(1., (share/.5)**2)
        drum_attack = math.sqrt(sum(v*v for v in rises[4:18])) / self.bass_peak
        rms = math.sqrt(sum(x*x for x in block) / HOP)
        # A causal path for attacks before the centre of the FFT window.
        # Require low-frequency dominance to reject bright transients.
        low, power = self.low, 0.
        for value in block:
            low += .090 * (value - low)
            power += low * low
        self.low = low
        bass = math.sqrt(power/HOP)
        # Absolute + relative prominence, independent of band auto-gain.
        # A quiet bass note can be the loudest in a passage without being a kick.
        strong_bass = (bass > max(.035, .48*self.loud_gate, rms*.60,
                                  self.low_mean*1.34, self.prev_low*1.22))
        if bass > max(.006, rms * .65, self.low_mean * 1.13, self.prev_low * 1.26):
            drum_attack = max(.80, drum_attack)
        if bass_power < max(.002, .22 * rms) and bass < .65 * rms:
            drum_attack = 0.
        if rms < .001 or share < .46:
            drum_attack = 0.
        self.drums.mean = min(.275, self.drums.mean)
        drum, bpm, phase = self.drums.tick(self.time, drum_attack, sensitivity)
        melody, mbpm, mphase = self.melody.tick(self.time, max(change, attacks[2] if norm else 0),
                                                sensitivity)
        self.fast += .16 * (rms - self.fast)
        self.slow += .009 * (rms - self.slow)
        past = self.history[0] if self.history else self.fast
        self.history.append(self.fast)
        if (self.time > 2 and drum and rms > max(.04, self.fast * 1.7, self.slow * 2)
                and self.fast > past * 1.2 and self.time > self.drop_until + 2):
            self.drop_until = self.time + 1.6
        if self.fast < .003:
            structure = "quiet"
        elif self.time < self.drop_until:
            structure = "drop"
        elif self.fast < self.slow * .50:
            structure = "breakdown"
        elif self.time > 2 and self.fast > max(.012, past * 1.4, self.slow * 1.15):
            structure = "build"
        else:
            structure = "verse"
        # Unclipped energy distinguishes a loud chorus even when energy == 1.
        self.loud_peak = max(self.fast, self.loud_peak * .999, .009)
        if len(self.history) < 50 or round(self.time/DT) % 5 == 0:
            self.loud_history.append(self.fast)
            sorted_levels = sorted(self.loud_history)
            self.loud_gate = sorted_levels[int(.72 * len(sorted_levels))]
        # Sustained broadband energy identifies dense arrangements where
        # a kick need not produce a large jump in overall bass amplitude.
        # Treble can enable this path, but can never trigger a pulse itself.
        self.high_mean += .06 * (levels[3] - self.high_mean)
        busy = (self.high_mean > .36 * self.fast and
                self.fast > max(.08, .80 * self.loud_peak, .76 * self.loud_gate))
        self.activity += .08 * (float(busy) - self.activity)
        dense = self.activity > .57 and self.fast > max(.07, .72 * self.loud_peak)
        bass_accent = (dense and drum_attack >= .28 and level > .5
                       and bass_power > max(.04, .50 * self.fast))
        sustained, impact, modulation = self.background.observe(
            bass_bins, bass_power, levels[2]+levels[3], dense, self.time-self.drums.last,
            bass, self.low_mean, self.prev_low, rms, share)
        self.prev_low = bass
        self.low_mean += .14 * (bass - self.low_mean)
        floor = max(self.loud_gate, .72 * self.loud_peak)
        lift = (self.fast - floor) / max(.008, .115 * self.loud_peak)
        self.drive += .10 * (float(drum) - self.drive)
        heat = min(1., max(0., lift + min(.13, self.drive) + .15 * (structure in ("build","drop"))))
        heat *= min(1., self.fast / .055)
        if structure in ("quiet", "breakdown"):
            heat = 0.
        return dict(time=self.time, bands=bands, onset=drum or melody, drum=drum,
                    sustained=sustained, impact=impact, modulation=modulation,
                    dense=dense, bass_accent=bass_accent,
                    heat=heat, rms=rms, low_level=level, strong_bass=strong_bass,
                    bass_hz=round((4+bass_bins.index(max(bass_bins)))*RATE/N) if level > .1 else 0,
                    tempo=bpm, phase=phase, melody_onset=melody, melody_tempo=mbpm,
                    melody_phase=mphase, flux=flux, centroid=centroid, chroma=pitch,
                    note=NOTE_NAMES[pitch.index(max(pitch))] if norm else "",
                    key=key, tonic=tonic if key else None, energy=min(1., rms * 5),
                    envelope=min(1., self.fast * 5), structure=structure)
