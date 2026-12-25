"""Opt-in, device-bound historical ACK observations (advisory only).
Actual success receipts, no audio/map/title/clock position; no scheduler imports.
"""
from profile_paths import DATA_HOME
from collections import defaultdict,Counter
from pathlib import Path
from dataclasses import dataclass
from math import ceil,isfinite
import json,os,stat,tempfile,threading,time
from passive_timing_0214 import identity,valid_receipt
from ack_classes_0218 import context
try:import fcntl
except ImportError:fcntl=None
ROOT=DATA_HOME/'historical-ack'
AGE=12*3600.
MAX_ROWS=4096
MAX_PER=128
MAX_PENDING=512
MAX_BYTES=4*1024**2
MIN_N=24
EXACT_N=3
SCHEMA=1
SOURCE="normal-music-actual-ack-v1"
ARCHIVE_SOURCE="normal-music-diagnostic-archive-v1"

def number(x):
    try:return type(x) in (int,float) and isfinite(x)
    except OverflowError:return False
def integer(x,a,b):return type(x) is int and a<=x<=b
def gap_class(g):return "rapid" if g<=.012 else "delayed"
def stream(r):return r["device"],r["link"],r["generation"]
def key(r):return (*stream(r),r["before"],r["after"])

class Recorder:
    def __init__(self,device):
        if not identity(device):raise ValueError("device identity required")
        self.device=device;self.previous=None;self.stream=None;self.after=None;self.session=None
        self.rejected=0;self.reconnects=0;self.blocked=False
    def clear(self):self.previous=None
    def failure(self):self.previous=None;self.rejected+=1;self.blocked=True
    def observe(self,ctx,route,runs,brightness,sent,ack,wall,session,receipt,confirmed=True):
        if (confirmed is not True or not valid_receipt(receipt,self.device)
                or not all(number(x) for x in (sent,ack,wall))
                or not 0<=sent<=ack or wall<=0 or not (.020 if route=="bulk" else .005)<=ack-sent<=30
                or type(session) is not str or not 0<len(session)<=64):
            self.failure();return
        st=stream(receipt)
        if self.stream!=st or self.session!=session:
            if self.stream is not None:self.blocked=True
            self.previous=None;self.after=None;self.stream=st;self.session=session;self.reconnects+=1
        if self.after is not None and receipt["before"]<self.after:
            self.failure();return
        if self.after!=receipt["before"]:
            if self.after is not None:self.blocked=True
            self.previous=None
        self.after=receipt["after"]
        ident=context(ctx,session,brightness)
        if (ident is None or route not in ("fill","bulk") or not integer(runs,1,200)
                or (route=="fill" and runs!=1)):
            self.clear();return
        prev=self.previous
        if prev is not None and (sent<prev[3] or wall<prev[4]):self.failure();return
        same=(prev is not None and ident==prev[0] and stream(prev[5])==st
              and prev[5]["after"]==receipt["before"] and 0<=sent-prev[3]<=1.25)
        category=("entry" if same and prev[1]=="fill" else "bulk") if route=="bulk" else (
            "return" if same and prev[1]=="bulk" else "direct" if same and prev[1]=="fill" else "fill")
        # Paired row contains the *actual* previous receipt and observed gap.
        # No guessing return suitability from a later direct/idle fill.
        paired=category in ("entry","return","direct")
        if paired:self.blocked=False
        row=dict(receipt=dict(receipt),previous=dict(prev[5]) if paired else None,
                 at=wall,route=category,runs=prev[2] if category=="return" else runs,
                 cost=ack-sent,gap=sent-prev[3] if paired else None,brightness=brightness)
        self.previous=(ident,route,runs,ack,wall,dict(receipt))
        return row

def valid(row,device,now):
    if (type(row) is not dict or set(row)!={"receipt","previous","at","route","runs","cost","gap","brightness"}
            or not valid_receipt(row["receipt"],device) or not number(row["at"]) or not 0<row["at"]<=now
            or not integer(row["runs"],1,200) or not integer(row["brightness"],0,100)
            or row["route"] not in ("entry","bulk","return","direct","fill")
            or not number(row["cost"]) or not (.020 if row["route"] in ("entry","bulk") else .005)<=row["cost"]<=30):
        return False
    route=row["route"];p=row["previous"];r=row["receipt"]
    if route in ("entry","return","direct"):
        if (not valid_receipt(p,device) or stream(p)!=stream(r) or p["after"]!=r["before"]
                or not number(row["gap"]) or not 0<=row["gap"]<=1.25):return False
    elif p is not None or row["gap"] is not None:return False
    return route not in ("direct","fill") or row["runs"]==1

def clean(rows,device,now):
    if not identity(device) or not number(now) or type(rows) is not list or len(rows)>MAX_ROWS+MAX_PENDING:
        raise ValueError("invalid bounded ACK history")
    seen={}
    for row in rows:
        if not valid(row,device,now):raise ValueError("invalid ACK record")
        k=key(row["receipt"])
        if k in seen and seen[k]!=row:raise ValueError("conflicting receipt")
        seen[k]=row
    fresh=[r for r in seen.values() if 0<=now-r["at"]<=AGE]
    # Reject overlapping receipts on one link even if their IDs differ.
    tracks=defaultdict(list)
    for r in fresh:tracks[stream(r["receipt"])].append(r["receipt"])
    for records in tracks.values():
        last=-1
        for r in sorted(records,key=lambda x:x["before"]):
            if r["before"]<last:raise ValueError("overlapping receipt sequence")
            last=r["after"]
    by=defaultdict(list)
    for r in sorted(fresh,key=lambda r:r["at"]):
        kind=gap_class(r["gap"]) if r["route"]=="return" else r["route"]
        by[(r["route"],kind,r["runs"],r["brightness"])].append(r)
    bounded=[x for bucket in by.values() for x in bucket[-MAX_PER:]]
    return sorted(bounded,key=lambda r:r["at"])[-MAX_ROWS:]

def exact_stats(rows,now):
    grouped=defaultdict(list)
    for r in rows:
        category=r["route"]+(":"+gap_class(r["gap"]) if r["route"]=="return" else "")
        grouped[(category,r["brightness"],r["runs"])].append(r)
    out=[]
    for (category,bri,n),samples in sorted(grouped.items()):
        values=sorted(r["cost"] for r in samples)
        out.append(dict(route=category,brightness=bri,runs=n,n=len(values),
                        max_ms=round(values[-1]*1000,3),p95_ms=round(values[ceil(.95*len(values))-1]*1000,3) if len(values)>=MIN_N else None,
                        age_s=round(now-max(r["at"] for r in samples),3)))
    return out

def qualify(rows,device,now):
    """Conservative historical estimates, no authority. Never classify delayed
    as rapid; do not bridge brightness or exact run counts. Entry and return
    count >=24 each for the candidate brightness/gap lane; >=3 each per count.
    """
    try:rows=clean(rows,device,now)
    except (TypeError,ValueError):return []
    results=[]
    for bri in sorted({r["brightness"] for r in rows}):
        entries=[r for r in rows if r["brightness"]==bri and r["route"]=="entry" and r["runs"]>=2]
        if len(entries)<MIN_N:continue
        for gc in ("rapid","delayed"):
            returns=[r for r in rows if r["brightness"]==bri and r["route"]=="return" and gap_class(r["gap"])==gc]
            if len(returns)<MIN_N:continue
            for n in sorted({r["runs"] for r in entries}):
                en=[r for r in entries if r["runs"]==n];ret=[r for r in returns if r["runs"]==n]
                if min(len(en),len(ret))<EXACT_N:continue
                # Exact class maxima plus conservative margin. Retain slower
                # standalone bulk observations of the *same* run count.
                extra=[r for r in rows if r["brightness"]==bri and r["runs"]==n and r["route"]=="bulk"]
                worst_entry=max(r["cost"] for r in en+extra)
                worst_return=max(r["cost"] for r in ret)
                results.append(dict(runs=n,brightness=bri,return_gap_class=gc,entry_n=len(en),return_n=len(ret),
                                    total_entry_n=len(entries),total_return_n=len(returns),
                                    entry_guard_s=worst_entry+.04,return_guard_s=worst_return+.045,
                                    return_gap_max_s=max(r["gap"] for r in ret),
                                    oldest_age_s=now-min(r["at"] for r in en+ret+extra),
                                    authority=False))
    return results

def read(path,device,now,*,cleaner=clean):
    try:fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:return []
    with os.fdopen(fd,"rb") as f:
        a=os.fstat(f.fileno())
        if not stat.S_ISREG(a.st_mode) or not 0<a.st_size<=MAX_BYTES:raise ValueError("invalid history store")
        def unique(entries):
            d={}
            for k,v in entries:
                if k in d:raise ValueError("duplicate history field")
                d[k]=v
            return d
        data=f.read(MAX_BYTES+1);b=os.fstat(f.fileno())
        if len(data)!=a.st_size or a.st_mtime_ns!=b.st_mtime_ns or a.st_ctime_ns!=b.st_ctime_ns:raise ValueError("history changed")
        obj=json.loads(data,object_pairs_hook=unique)
    if (type(obj) is not dict or set(obj)!={"schema","source","device","rows"} or obj["schema"]!=SCHEMA
            or obj["source"]!=(SOURCE if cleaner is clean else ARCHIVE_SOURCE) or obj["device"]!=device):raise ValueError("history device/schema mismatch")
    return cleaner(obj["rows"],device,now)

def persist(path,device,pending,now,*,cleaner=clean):
    if fcntl is None:raise OSError("safe locking unavailable")
    root=path.parent
    if root.is_symlink() or root.parent.is_symlink() or not root.parent.is_dir():raise OSError("unsafe history profile")
    root.mkdir(mode=0o700,exist_ok=True)
    if root.is_symlink() or root.resolve()!=root.absolute():raise OSError("unsafe history directory")
    fd=os.open(path.with_suffix(".lock"),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):raise OSError("history lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        rows=cleaner(read(path,device,now,cleaner=cleaner)+pending,device,now)
        data=json.dumps(dict(schema=SCHEMA,source=SOURCE if cleaner is clean else ARCHIVE_SOURCE,device=device,rows=rows),separators=(",",":"),allow_nan=False)
        if len(data.encode())>MAX_BYTES:raise ValueError("history byte bound")
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(mode="w",prefix=".history-",dir=root,delete=False) as f:
                tmp=f.name;f.write(data);f.flush();os.fsync(f.fileno())
            os.replace(tmp,path);tmp=None
            dfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:os.fsync(dfd)
            finally:os.close(dfd)
        finally:
            if tmp is not None:
                try:os.unlink(tmp)
                except FileNotFoundError:pass
        return rows
    finally:os.close(fd)

class HistoricalAckTiming:
    def __init__(self,device,*,root=ROOT,wall=time.time):
        if not identity(device):raise ValueError("device identity required")
        root=Path(root)
        if root.is_symlink() or root.parent.is_symlink() or not root.parent.is_dir():raise OSError("history profile")
        self.device=device;self.path=root/(device+".json");self.wall=wall
        self.rows=read(self.path,device,wall());self.recorder=Recorder(device)
        from historical_ack_0220 import NaturalValidation,archive_clean,archive_summary
        self.natural=NaturalValidation(device);self.archive_path=root/(device+".archive.json")
        self.archive_error=False
        try:self.archive_rows=read(self.archive_path,device,wall(),cleaner=archive_clean)
        except (OSError,ValueError,TypeError,RecursionError):self.archive_error=True;self.archive_rows=[]
        self._natural_summary=dict(status="waiting_for_ordinary_ack",ordinary_n=0,advisory=[],expires_at=None,authority=False)
        self._natural_revision=self.natural.revision
        self.pending=[];self.lock=threading.Lock();self.wake=threading.Event();self.closed=threading.Event();self.error=False
        self.observed=Counter();now=wall()
        archive_detail=archive_summary(self.archive_rows,self.device,now) if not self.archive_error else dict(expired_n=0,authority=False)
        self._summary=self._summarize(self.rows,now)|{"diagnostic_archive":archive_detail|{"error":self.archive_error}}
        self.worker=threading.Thread(target=self._write,name="rgb-ack-history",daemon=True);self.worker.start()
    def clear(self):
        self.recorder.clear()
        with self.lock:self.natural.clear()
    def failure(self):
        self.recorder.failure()
        with self.lock:self.natural.failure()
    def observe(self,*args,**kwargs):
        if self.closed.is_set() or self.error:return
        row=self.recorder.observe(*args,**kwargs)
        with self.lock:
            self.natural.observe(*args,**kwargs)
            if row is None:return
            if len(self.pending)>=MAX_PENDING:
                self.error=True;self.pending.clear();self.wake.set();return
            self.pending.append(row);self.observed[row["route"]]+=1
            if len(self.pending)>=32:self.wake.set()
    def _write(self):
        from historical_ack_0220 import archive_clean,archive_summary
        archive_seed=list(self.rows)
        # Prune stale rows on startup/at most hourly when archive exists.
        # Nothing happens on opt-out (collector never constructed).
        archive_pruned_at=None
        while True:
            self.wake.wait(5.);self.wake.clear()
            with self.lock:
                pending=self.pending;self.pending=[]
                if self.error:return
            now=self.wall()
            should_archive=(pending or archive_seed or
                            (self.archive_path.exists() and (archive_pruned_at is None or now-archive_pruned_at>=3600)))
            if should_archive and not self.archive_error:
                try:
                    existing={key(r["receipt"]):r for r in self.archive_rows}
                    if any(key(r["receipt"]) in existing and existing[key(r["receipt"])]!=r for r in archive_seed):
                        raise ValueError("conflicting fresh/archive receipt")
                    missing=[r for r in archive_seed if key(r["receipt"]) not in existing]
                    # Seed only absent rows; if old archive at cap, trim
                    # planned seed before appending to retain hard buffer bound.
                    capacity=max(0,MAX_ROWS+MAX_PENDING-len(self.archive_rows)-len(pending))
                    archive_rows=persist(self.archive_path,self.device,missing[-capacity:] + pending if capacity else pending,now,cleaner=archive_clean)
                    with self.lock:self.archive_rows=archive_rows
                    archive_seed=[];archive_pruned_at=now
                except (OSError,ValueError,TypeError,RecursionError):
                    with self.lock:self.archive_error=True
            if pending:
                try:rows=persist(self.path,self.device,pending,self.wall())
                except (OSError,ValueError,TypeError,RecursionError):
                    with self.lock:self.error=True
                    return
                with self.lock:self.rows=rows
            # Expiration and exact/advisory grouping happen off telemetry's
            # lock. Snapshot is a bounded cached summary, refreshed <=5s.
            try:
                now=self.wall();summary=self._summarize(self.rows,now)
                # Copy bounded current-session observations so no historical
                # scans run under telemetry's hot-path lock.
                import copy
                with self.lock:
                    natural=copy.deepcopy(self.natural)
                    archive_error=self.archive_error
                natural_summary=natural.status(self.rows,now)
                archive_detail=archive_summary(self.archive_rows,self.device,now) if not archive_error else dict(expired_n=0,authority=False,error=True)
            except (ValueError,TypeError,OverflowError):
                with self.lock:self.error=True
                return
            with self.lock:
                self._summary=summary|{"diagnostic_archive":archive_detail|{"error":archive_error}}
                self._natural_summary=natural_summary;self._natural_revision=natural.revision
            if self.closed.is_set():return
    def _summarize(self,rows,now):
        rows=clean(rows,self.device,now)
        return dict(n=len(rows),exact=exact_stats(rows,now),estimates=qualify(rows,self.device,now),
                    checked_at=now,expires_at=min((r["at"]+AGE for r in rows),default=now+AGE))
    def snapshot(self):
        with self.lock:
            now=self.wall()
            # Never silently call an expired or future summary fresh even
            # if the async worker has not had its next refresh yet.
            valid=not self.error and self._summary["checked_at"]<=now<=self._summary["expires_at"]
            detail=self._summary if valid else dict(n=0,exact=[],estimates=[],checked_at=None,expires_at=None)
            if self.recorder.blocked:detail=detail|dict(estimates=[])
            natural=self._natural_summary
            if (not valid or self.closed.is_set() or self._natural_revision!=self.natural.revision
                 or natural["expires_at"] is None or natural["expires_at"]<now
                 or (self.natural.last_wall is not None and self.natural.last_wall>now)):
                natural=dict(status="waiting_for_ordinary_ack",ordinary_n=0,advisory=[],expires_at=None,authority=False)
            # The separately retained diagnostics are never exposed as
            # qualifying fresh samples, even when the fresh snapshot expires.
            archive=self._summary.get("diagnostic_archive",dict(expired_n=0,authority=False,error=self.archive_error))
            detail=detail|dict(natural_validation=natural,diagnostic_archive=archive)
            return dict(recording=not self.closed.is_set() and not self.error,error=self.error,authority=False,
                        ttl_s=AGE,observed=dict(self.observed),pending=len(self.pending),
                        rejected=self.recorder.rejected,reconnects=self.recorder.reconnects,
                        continuity_blocked=self.recorder.blocked,
                        scope="historical true transport ACK; not fresh or optical proof",**detail)
    def close(self):
        self.closed.set();self.wake.set();self.worker.join(.5)
        if self.worker.is_alive():self.error=True
