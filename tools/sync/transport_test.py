"""Manual static samples for actual command/ACK timing, not a flash test."""
from profile_paths import DATA_HOME
from itertools import groupby
from statistics import median
import json
import os
import time
import math
import tempfile
from pathlib import Path

PATTERNS=("fill","zones12","pairs22","steps12","alternate11")
A="#010201"
B="#010102"
LEDS=200


def sample(pattern,variant):
    if pattern not in PATTERNS or type(variant) is not int or not 0<=variant<=2:
        raise ValueError("Неизвестный образец")
    if pattern=="fill":
        p=[A if variant%2==0 else B]*LEDS
    elif pattern=="zones12":
        p=[A if (i*12//LEDS+variant)%2==0 else B for i in range(LEDS)]
    elif pattern=="pairs22":
        p=[A if ((i+variant)//2)%2==0 else B for i in range(LEDS)]
    elif pattern=="steps12":
        p=[A if (i+variant)%3==0 else B for i in range(LEDS)]
    else:
        p=[A if (i+variant)%2==0 else B for i in range(LEDS)]
    return p,len(list(groupby(p)))


def recent(samples,now,max_age=300.):
    return [row for row in samples if 0<=now-row[0]<=max_age]


def report(rows,now):
    result={}
    for name,samples in rows.items():
        samples=recent(samples,now)
        if not samples:continue
        dt=[x[1] for x in samples]
        result[name]=dict(runs=max(x[2] for x in samples),
                          samples_ms=[round(x*1000,1) for x in dt],
                          median_ms=round(median(dt)*1000,1),
                          worst_ms=round(max(dt)*1000,1),
                          estimated_hz=round(1/max(.001,max(dt)),2))
    return result


PROFILE=DATA_HOME/'transport-calibration.json'
RETENTION=12*3600.
SOURCE_LIVE="manual-controller-ack-v1"
SOURCE_HISTORY="verified-user-measurement-restored-v1"
VALID_RUNS={"fill":(1,1),"zones12":(12,12),"pairs22":(100,101),"steps12":(133,134),"alternate11":(200,200)}

def credible(pattern, seconds, count):
    if pattern not in VALID_RUNS or type(seconds) not in (int,float) or not math.isfinite(seconds):
        return False
    low,high=VALID_RUNS[pattern]
    # Deliberately permissive floors, but an instantaneous software stub
    # cannot become a physical calibration. No extrapolated measurements.
    floor=.005 if pattern=="fill" else .020
    return floor<=seconds<=5 and type(count) is int and low<=count<=high


def persist(device,rows,now_mono=None,now_wall=None,path=PROFILE):
    now_mono=time.monotonic() if now_mono is None else now_mono
    now_wall=time.time() if now_wall is None else now_wall
    saved={}
    for k,v in rows.items():
        entries=[[now_wall-(now_mono-t),d,r] for t,d,r in recent(v,now_mono,RETENTION) if credible(k,d,r)]
        if entries:saved[k]=entries[-3:]
    if not saved:
        return False
    payload={"device":device,"at":now_wall,"source":SOURCE_LIVE,"samples":saved}
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=path.name+".",suffix=".tmp",dir=path.parent)
    try:
        with os.fdopen(fd,"w") as out:json.dump(payload,out,allow_nan=False)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return True


def load(device,now_mono=None,now_wall=None,path=PROFILE):
    now_mono=time.monotonic() if now_mono is None else now_mono
    now_wall=time.time() if now_wall is None else now_wall
    try:
        obj=json.loads(path.read_text())
        if obj.get("device")!=device or obj.get("source") not in (SOURCE_LIVE,SOURCE_HISTORY):return {}
        out={}
        for k,rows in obj["samples"].items():
            if k not in PATTERNS:continue
            valid=[]
            for stamp,sec,count in rows[-3:]:
                age=now_wall-stamp
                if 0<=age<=RETENTION and credible(k,sec,count):
                    valid.append((now_mono-age,sec,count))
            if valid:out[k]=valid
        return out
    except (OSError,TypeError,ValueError,KeyError,AttributeError):
        return {}
