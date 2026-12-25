"""Historical, time-bounded ordinary compact/recovery prior. Never fresh ACK.
The manual recovery rows are deliberately ignored: they are >=1.25s delayed.
Only original optional compact geometry is eligible under the final deadline.
"""
from pathlib import Path
from dataclasses import dataclass
import json, math, re, time, os, stat
from transport_manual import ManualTransport, PROFILE as MANUAL
MAX_AGE=12*3600.
PROFILE=MANUAL.with_name("transport-rapid-prior.json")
BINS=(2,3,6,12,14)
HEX=re.compile(r"[0-9a-f]{64}")
@dataclass(frozen=True)
class Prior:
    stamp:float
    entry_estimate:float
    bulk_tail:float
    restore_tail:float
    manual_n:int
    rapid_n:int
    allowed_runs:tuple=()
    basis:str='manual-and-historical'

def finite(x):return type(x) in (int,float) and math.isfinite(x)

def read(path):
    fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=131072:raise ValueError("invalid prior")
        return json.loads(f.read(131073))

def parse(device,manual,history,now_mono,now_wall):
    if (not finite(now_mono) or not finite(now_wall) or type(manual) is not dict or type(history) is not dict or set(history)!={"schema","device","source","sha256","captured_at","compact","rapid"}
            or history["schema"]!=1 or history["device"]!=device or history["source"]!="ordinary-controller-rapid-ack-v1"
            or type(history["sha256"]) is not str or not HEX.fullmatch(history["sha256"])
            or not finite(history["captured_at"]) or not 0<=now_wall-history["captured_at"]<=MAX_AGE):return None
    m=[]
    for runs in BINS:
        rows=manual.get("bulk:"+str(runs),[])
        if type(rows) is not list:return None
        times=[(r["at"],r["ack_s"]) for r in rows if type(r) is dict and finite(r.get("at")) and finite(r.get("ack_s"))
               and 0<=now_wall-r["at"]<=MAX_AGE and r.get("gap_s") is None]
        if len(times)<3 or len(set(times))!=len(times) or any(not .020<=d<=.25 for _,d in times):return None
        m.extend(times)
    groups=[]
    for label,nrow in (("compact",2),("rapid",3)):
        xs=history[label]
        if type(xs) is not list or not 24<=len(xs)<=256:return None
        good=[]
        for row in xs:
            if type(row) is not list or len(row)!=nrow or not all(finite(x) for x in row):return None
            stamp,duration=row[:2]
            if not 0<=now_wall-stamp<=MAX_AGE or stamp>history["captured_at"] or not .005<=duration<=.5:return None
            if label=="rapid" and not 0<=row[2]<=.012:return None
            good.append((stamp,duration))
        if len(set(good))!=len(good):return None
        groups.append(good)
    compact,rapid=groups
    # The old recovery_slot estimate is a candidate prefilter, NOT the
    # final radio reservation. The latter deliberately covers observed tails.
    pre=max(x[1] for x in m)+.025
    bulk=max(.300,max(x[1] for x in compact)+.04,max(x[1] for x in m)+.04)
    restore=max(.140,max(x[1] for x in rapid)+.045)
    if pre>.25 or bulk>.36 or restore>.18:return None
    oldest=min(t for t,_ in m+compact+rapid)
    return Prior(now_mono-(now_wall-oldest),pre,bulk,restore,len(m),len(rapid))

def load(device,now_mono,now_wall=None,*,manual_path=MANUAL,history_path=PROFILE):
    now_wall=time.time() if now_wall is None else now_wall
    try:
        store=ManualTransport(device,manual_path)
        if store.warning:return None
        return parse(device,store.rows,read(history_path),now_mono,now_wall)
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return None
