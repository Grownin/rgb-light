"""Read only selected local pilot files. Feature times are integer 10 ms ticks."""
from array import array
import hashlib
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import time
import zlib

from music_engine import BINS, N, PITCH, fft
from pilot_forms import ROOT, NAMES
from pilot_kicks import kick_map, refine_kicks

VERSION = "cpu-1.7"
TYPES = ("quiet", "verse", "build", "drop", "breakdown")


def byte(v):
    return max(0, min(255, round(v*255)))


class Envelope:
    """30 ms tapered RMS, sampled every 10 ms, stable between hop boundaries."""
    weights = [math.sin(math.pi*(i+.5)/12)**2/480 for i in range(12)]

    def __init__(self):
        self.power = [0]*12

    def tick(self,block):
        self.power = self.power[4:] + [sum(x*x for x in block[j:j+20]) for j in range(0,80,20)]
        energy = sum(x*w for x,w in zip(self.power,self.weights))
        return round(8*math.log2(max(1,energy)))


def decode(path):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
           "-i", str(path), "-map", "0:a:0", "-vn"]
    h = hashlib.sha256()
    with subprocess.Popen(cmd+["-f","s32le","-"], stdout=subprocess.PIPE) as proc:
        while data := proc.stdout.read(262144):
            h.update(data)
        if proc.wait():
            raise ValueError(path)
    raw = subprocess.check_output(cmd+["-ac","1","-ar","8000","-f","s16le","-"])
    pcm = array("h",raw)
    if sys.byteorder != "little":
        pcm.byteswap()
    return h.hexdigest()+"-"+str(len(pcm)), pcm


def spectrum(pcm):
    env = Envelope()
    logs = [env.tick(pcm[i:i+80]) for i in range(0,len(pcm)-79,80)]
    padded = array("h",[0])*(N//2)+pcm+array("h",[0])*N
    prev = [0.]*N
    background = [0.]*N
    details = []
    rows, chroma, spectra = [], [], []
    pitch = [0.]*12
    try:
        import numpy as np
    except ImportError:
        np=None
    if np is not None:
        from music_engine import HANN
        window=np.asarray(HANN)
        samples=np.frombuffer(padded,dtype=np.int16)
    for t in range(0,len(logs),2):
        if np is None:
            m=[abs(x)/(32768*N/4) for x in fft(padded[t*80:t*80+N])]
        else:
            z=np.fft.rfft(samples[t*80:t*80+N]*window)
            m=(np.abs(z[:-1])/(32768*N/4)).tolist()
        spectra.append([round(500*v) for v in m[4:14]])
        total = sum(m[2:])
        rises = [max(0.,a-b) for a,b in zip(m,prev)]
        # A sustained partial should not mask a new note in another bin.
        changed = [max(0.,v-b) for v,b in zip(m,background)]
        background = [.82*b+.18*v for v,b in zip(m,background)]
        def novelty(lo,hi):
            return math.sqrt(sum(v*v for v in changed[lo:hi]))
        # Melodic attacks need tonal peaks as well as a rise in level.
        tonal = sum(changed[i]**2 for i in range(25,210)
                    if m[i-1]<m[i]>=m[i+1])
        details.append([byte(novelty(4,14)*2.1),byte(novelty(4,8)*2.8),
                        byte(math.sqrt(tonal)*4),byte(novelty(180,508)*7),
                        byte(novelty(8,29)*3)])
        prev = m
        energy = math.sqrt(sum(a*a for a in m[2:]))
        confidence = byte(energy/.018)
        centroid = sum(k*x for k,x in enumerate(m))/max(.001,total)/(N/2)
        flux = sum(rises[2:])/max(.01,total)
        bands, attacks, scores = [], [], []
        for region in BINS:
            power = math.sqrt(sum(x*x for x in m[region]))
            rise = math.sqrt(sum(x*x for x in rises[region]))
            bands.append(byte(math.sqrt(power)))
            attacks.append(byte(rise/max(.004,power)))
            scores.append(byte(power/.025))
        rows.append([byte(energy),byte(centroid),byte(flux),confidence,*bands,*attacks,*scores])
        for k,n in PITCH.items():
            if m[k] > .003 and m[k-1] < m[k] >= m[k+1]:
                pitch[n] += m[k]**2
        if t%20 == 18 or t+2 >= len(logs):
            norm = max(.0001,sum(pitch))
            p = [v/norm for v in pitch]
            score, key = max((p[n]+.68*p[(n+third)%12]+.55*p[(n+7)%12], n+12*(third==3))
                             for n in range(12) for third in (3,4))
            chroma.append([*[byte(v) for v in p],key,byte(score*min(1,norm/.002))])
            pitch = [0.]*12
    return logs, rows, chroma, spectra, details


def events(rows):
    onsets = [[] for _ in range(4)]
    pulse = [0.]*(len(rows)*2)
    for i,r in enumerate(rows):
        for b in range(4):
            a = r[8+b]
            if a < 36 or a != max(x[8+b] for x in rows[max(0,i-2):i+3]):
                continue
            prev = rows[max(0,i-20):max(1,i-3)]
            before = statistics.median(x[4+b] for x in prev)
            after = max(x[4+b] for x in rows[i:i+5])
            growth = (after-before)/max(16,after)
            strength = min(1, a/128)*min(1,after/70)*min(1,after**2/6400+.2)
            q = byte(strength*min(1,.48+growth)*max(x[12+b] for x in rows[i:i+4])/255)
            if q < 35:
                continue
            # Correct the early rise of a centred Hann window.
            t = i*2+2
            if onsets[b] and t-onsets[b][-1][0] < 8:
                if q <= onsets[b][-1][1]:
                    continue
                onsets[b].pop()
            onsets[b].append([t,q])
    for b,band in enumerate(onsets):
        for t,q in band:
            if t < len(pulse):
                pulse[t] += (1.,1.,.75,.65)[b]*q/255
    return onsets,pulse


def grid(pulse):
    # Local tatum candidates, continuity prior and phase fit over an 8 s window.
    beats, tempos = [], []
    last = 0
    for start in range(0,len(pulse),400):
        lo = max(0,min(start-200,len(pulse)-800))
        x = pulse[lo:lo+800]
        peaks = [(k,v) for k,v in enumerate(x) if v]
        smooth = [sum(x[max(0,k-3):k+4]) for k in range(len(x))]
        total = sum(v*v for _,v in peaks) or 1
        def score(lag):
            return sum(v*smooth[k-lag] for k,v in peaks if k>=lag)/total
        scores = {d:score(d) for d in range(30,183)}
        lag = max(range(31,91), key=lambda d:(scores[d]+.45*scores[2*d])*
                  (1+.18*math.exp(-((d-last)/4)**2)+.08*math.exp(-((d-50)/18)**2)))
        def fit(period):
            bins = [0.]*round(period)
            for k,v in peaks:
                bins[round(k%period)%len(bins)] += v
            return max((sum(bins[(j+d)%len(bins)] for d in range(-3,4)),j)
                       for j in range(len(bins)))
        (weight,phase),period = max((fit(p/4),p/4) for p in range(4*lag-8,4*lag+9))
        concentration = weight/max(.1,sum(v for _,v in peaks))
        q = byte(min(1,weight/(len(x)/period)) * min(1,scores[lag]*1.65)
                 * min(1,concentration*2.8))
        if q >= 100:
            last = period
        tempos.append([start,round(6000/period,2) if q>=45 else 0,q])
        if q < 45:
            continue
        t = lo+phase
        while t < min(start+400,len(pulse)):
            if t>=start and (not beats or t-beats[-1][0]>.62*period):
                beats.append([round(t),q])
            t += period
    return beats,tempos


def sections(rows):
    env = [statistics.mean(x[0] for x in rows[i:i+50]) for i in range(0,len(rows),50)]
    high = max(5,sorted(env)[int(.83*len(env))])
    result = []
    for i,value in enumerate(env):
        prev = statistics.mean(env[max(0,i-6):i] or [value])
        later = statistics.mean(env[i:i+4])
        if value < 2:
            label,q = "quiet",1
        elif later>.79*high and later-prev>.21*high:
            label,q = "drop",.55+(later-prev)/high
        elif later-value>.15*high and value>=prev*.95:
            label,q = "build",.5+(later-value)/high
        elif later < .58*high and prev>later*1.18:
            label,q = "breakdown",.5+(prev-later)/high
        else:
            label,q = "verse",.68 if abs(later-prev)<.2*high else .38
        if not result or label != result[-1][1] or abs(byte(q)-result[-1][2])>75:
            result.append([100*i,label,byte(q)])
    return result


def analyze(pcm):
    logs,rows,chroma,spectra,details = spectrum(pcm)
    attacks,pulse = events(rows)
    beats,tempos = grid(pulse)
    shifted = []
    for offset in (20,40,60):
        phase = Envelope()
        shifted.append([phase.tick(pcm[i:i+80]) for i in range(offset,len(pcm)-79,80)])
    kicks = kick_map(rows)
    return dict(details=details, kicks=kicks, refined=refine_kicks(rows,spectra,kicks),half=shifted,analyzer_version=VERSION, duration_samples=len(pcm), rate=8000,
                fingerprint=logs, frames=rows, chroma=chroma, onsets=attacks,
                beats=beats, tempo=tempos, sections=sections(rows))


def atomic(path,data):
    tmp = path.with_suffix(path.suffix+".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("numbers",type=int,nargs="*",help="Pilot numbers, default all")
    numbers=parser.parse_args().numbers
    if any(n<1 or n>len(NAMES) for n in numbers):
        parser.error("Неверный номер трека")
    paths = json.loads((ROOT/"tracks.json").read_text())
    if len(paths)!=len(NAMES):
        raise ValueError("Неверное число треков пилота")
    cache=ROOT/"catalog.json"
    catalog=json.loads(cache.read_text()) if cache.exists() else {}
    for n in dict.fromkeys(numbers or range(1,len(NAMES)+1)):
        name,s=NAMES[n-1],paths[n-1]
        path = Path(s).resolve(strict=True)
        if path.suffix.lower() != ".flac" or name.lower() not in path.stem.lower():
            raise ValueError(name)
        start = time.perf_counter()
        uid,pcm = decode(path)
        data = analyze(pcm)
        data["id"] = uid
        blob = zlib.compress(json.dumps(data,separators=(",",":"),allow_nan=False).encode())
        atomic(ROOT/(uid+".rgbz"),blob)
        tags = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_entries",
            "format_tags=artist,title,album,genre","-of","json",str(path)]))["format"].get("tags",{})
        catalog[name] = dict(id=uid,tags=tags,seconds=round(time.perf_counter()-start,2),
                             size=len(blob))
        print(name,catalog[name]["seconds"],len(blob),len(data["beats"]),flush=True)
    atomic(ROOT/"catalog.json",json.dumps(catalog,ensure_ascii=False,indent=2).encode())

if __name__=="__main__":
    main()
