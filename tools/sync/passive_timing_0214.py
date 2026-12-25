"""Opt-in durable observed ACK timing. No controller requests or music data.
Every persisted row is an actual successful transaction tied to an opaque
physical identity; rapid rows additionally prove uninterrupted wire sequence.
"""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from hashlib import sha256
import json, math, os, re, stat, tempfile, threading, time
try:import fcntl
except ImportError:fcntl=None
from compact_bootstrap_0213 import Prior, PROFILE as LEGACY_PROFILE
ROOT=LEGACY_PROFILE.parent/"passive-timing-0214"
SCHEMA=1; SOURCE="same-device-wire-ack-v1"; AGE=12*3600.
MAX_ROWS=192; MAX_BYTES=512*1024
HEX=re.compile(r"[0-9a-f]{64}"); LINK=re.compile(r"[0-9a-f]{8}-[0-9a-f]{16}-[0-9a-f]{16}")
ROUTES=("compact","rapid","direct","delayed","idle")
U64=2**64

def number(x):return type(x) in (int,float) and math.isfinite(x)
def integer(x,lo,hi):return type(x) is int and lo<=x<=hi
def identity(x):return type(x) is str and HEX.fullmatch(x) is not None
def valid_receipt(x,device):
    return (type(x) is dict and set(x)=={"device","link","generation","before","after"} and identity(device)
            and x["device"]==device and type(x["link"]) is str and LINK.fullmatch(x["link"]) is not None
            and all(integer(x[k],0,U64-1) for k in ("generation","before","after")) and x["after"]>x["before"])

def valid_row(row,now):
    if (type(row) is not dict or set(row)!={"id","at","route","runs","cost","gap"} or not identity(row.get("id"))
            or not number(row.get("at")) or row["at"]>now or not number(row.get("cost")) or not .0005<=row["cost"]<=30
            or row.get("route") not in ROUTES):return False
    route=row["route"];gap=row["gap"]
    if row["cost"]<(.020 if route=="compact" else .005):return False
    if route=="compact":return integer(row["runs"],2,14) and gap is None
    if route=="rapid":return integer(row["runs"],2,14) and number(gap) and 0<=gap<=.012
    if route=="delayed":return integer(row["runs"],2,14) and number(gap) and .012<gap<=1.25
    return row["runs"]==1 and type(row["runs"]) is int and gap is None

def clean(rows,now):
    if type(rows) is not list or len(rows)>MAX_ROWS*len(ROUTES)*3:raise ValueError("invalid rows")
    seen={};recent={k:[] for k in ROUTES}
    for row in rows:
        if not valid_row(row,now):raise ValueError("invalid ACK record")
        old=seen.get(row["id"])
        if old is not None and old!=row:raise ValueError("conflicting receipt")
        seen[row["id"]]=row
    for row in seen.values():
        if 0<=now-row["at"]<=AGE:recent[row["route"]].append(row)
    return [r for k in ROUTES for r in sorted(recent[k],key=lambda x:x["at"])[-MAX_ROWS:]]

def read(path,device,now):
    try:fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:return []
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=MAX_BYTES:raise ValueError("invalid passive store")
        obj=json.loads(f.read(MAX_BYTES+1))
    if (type(obj) is not dict or set(obj)!={"schema","source","device","rows"} or obj["schema"]!=SCHEMA
            or obj["source"]!=SOURCE or obj["device"]!=device):raise ValueError("different passive transport identity")
    return clean(obj["rows"],now)

def qualify(rows,now_mono,now_wall):
    try:rows=clean(rows,now_wall)
    except (TypeError,ValueError):return None
    compact=[r for r in rows if r["route"]=="compact"];rapid=[r for r in rows if r["route"]=="rapid"]
    if min(len(compact),len(rapid))<24:return None
    count=Counter(r["runs"] for r in compact);rec=Counter(r["runs"] for r in rapid)
    # Never extrapolate to a run count without enough actual compact and
    # immediate-return receipts. All observed same-class tails still count.
    allowed=tuple(k for k in range(2,15) if count[k]>=3 and rec[k]>=3)
    if len(allowed)<2:return None
    entry=max(r["cost"] for r in compact)
    bulk=max(.300,entry+.04)
    restore=max(.140,max(r["cost"] for r in rapid)+.045)
    if entry>.25 or bulk>.36 or restore>.18:return None
    oldest=min(r["at"] for r in compact+rapid)
    return Prior(now_mono-(now_wall-oldest),entry,bulk,restore,len(compact),len(rapid),allowed,"passive-physical-ack")

@dataclass(frozen=True)
class Previous:
    link:str;generation:int;after:int;epoch:int;session:str;route:str;runs:int;ack:float
    track:str;anchor_generation:int|None;anchor_uid:str|None;brightness:int

class Recorder:
    """Pure classification (no IO/clock), one recorder per music session."""
    def __init__(self,device):
        if not identity(device):raise ValueError("missing device identity")
        self.device=device;self.previous=None
    def clear(self):self.previous=None
    def observe(self,ctx,route,runs,brightness,sent,ack,wall,session,receipt,confirmed=True):
        prev=self.previous;self.previous=None
        if (not confirmed or route not in ("fill","bulk") or type(ctx) is not dict
                or not isinstance(ctx.get("track"),str) or not ctx["track"].startswith("C · AI · ")
                or type(ctx.get("cues")) is not dict or ctx["cues"].get("mapped") is not True
                or type(ctx.get("map_epoch")) is not int or type(session) is not str or not session
                or not integer(brightness,2,3) or not all(number(v) for v in (sent,ack,wall))
                or not (.020 if route=="bulk" else .005)<=ack-sent<=30 or not valid_receipt(receipt,self.device)):return None
        if route=="bulk":
            if not integer(runs,2,14):return None
            bucket="compact";gap=None
        else:
            if runs!=1 or type(runs) is not int:return None
            gap=sent-prev.ack if prev is not None else None
            same=(prev is not None and prev.link==receipt["link"] and prev.generation==receipt["generation"]
                  and prev.after==receipt["before"] and prev.epoch==ctx["map_epoch"] and prev.session==session
                  and prev.track==ctx["track"] and prev.anchor_generation==ctx.get("sync_generation")
                  and prev.anchor_uid==ctx.get("sync_anchor_uid") and prev.brightness==brightness and 0<=gap<=1.25)
            if same and prev.route=="bulk":
                bucket="rapid" if gap<=.012 else "delayed";runs=prev.runs
            else:bucket="direct" if same and prev.route=="fill" else "idle";gap=None
        self.previous=Previous(receipt["link"],receipt["generation"],receipt["after"],ctx["map_epoch"],session,route,runs,ack,
                               ctx["track"],ctx.get("sync_generation"),ctx.get("sync_anchor_uid"),brightness)
        key=sha256(json.dumps(receipt,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return dict(id=key,at=wall,route=bucket,runs=runs,cost=ack-sent,gap=gap)

def persist(path,device,pending,now):
    if fcntl is None:raise OSError("safe locking unavailable")
    if path.parent.is_symlink() or path.parent.parent.is_symlink() or not path.parent.parent.is_dir():
        raise OSError("passive profile symlink or missing profile")
    path.parent.mkdir(mode=0o700,exist_ok=True)
    if path.parent.is_symlink() or path.parent.parent.is_symlink():raise OSError("passive profile symlink")
    lock=path.with_suffix(".lock")
    fd=os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):raise OSError("unsafe lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        rows=clean(read(path,device,now)+pending,now)
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(mode="w",prefix=".ack-",dir=path.parent,delete=False) as out:
                tmp=out.name
                json.dump(dict(schema=SCHEMA,source=SOURCE,device=device,rows=rows),out,separators=(",",":"),allow_nan=False)
                out.flush();os.fsync(out.fileno())
            os.replace(tmp,path);tmp=None
            dfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:os.fsync(dfd)
            finally:os.close(dfd)
        finally:
            if tmp is not None:
                try:os.unlink(tmp)
                except FileNotFoundError:pass
        return rows
    finally:os.close(fd)

class PassiveTiming:
    """Bounded async journal writer; never touches IO on observe."""
    def __init__(self,device,*,root=ROOT,wall=time.time):
        if not identity(device):raise ValueError("missing device identity")
        root=Path(root)
        if root.is_symlink() or root.parent.is_symlink() or not root.parent.is_dir():raise OSError("unsafe passive profile")
        self.device=device;self.path=root/(device+".json");self.wall=wall
        self.recorder=Recorder(device);self.lock=threading.Lock();self.pending=[]
        self.wake=threading.Event();self.closed=threading.Event();self.error=False
        if self.path.parent.is_symlink():raise OSError("passive timing directory symlink")
        self.rows=read(self.path,device,wall())
        self.observed=Counter();self.loaded=Counter(r["route"] for r in self.rows)
        self.worker=threading.Thread(target=self._write,name="rgb-ack-timing",daemon=True);self.worker.start()
    def prior(self,now_mono):return qualify(self.rows,now_mono,self.wall())
    def observe(self,*args,**kw):
        row=self.recorder.observe(*args,**kw)
        if row is None:return
        with self.lock:
            self.observed[row["route"]]+=1
            self.pending.append(row)
            if len(self.pending)>MAX_ROWS*2:
                # Losing evidence can understate the tail: don't publish partial
                # new batches. A subsequent genuine session may recover.
                self.error=True;self.pending.clear()
            elif len(self.pending)>=32:self.wake.set()
    def clear(self):self.recorder.clear()
    def _write(self):
        while True:
            self.wake.wait(5.);self.wake.clear()
            with self.lock:rows=self.pending;self.pending=[]
            if self.error:return
            if rows:
                try:persist(self.path,self.device,rows,self.wall())
                except (OSError,ValueError,TypeError):
                    # Don't overwrite a malformed file or lose slow evidence.
                    self.error=True;return
            if self.closed.is_set():return
    def snapshot(self):
        with self.lock:
            return dict(recording=not self.closed.is_set() and not self.error,error=self.error,
                        persisted=dict(self.loaded),observed=dict(self.observed))
    def close(self):
        self.closed.set();self.wake.set();self.worker.join(.25)
        if self.worker.is_alive():self.error=True
