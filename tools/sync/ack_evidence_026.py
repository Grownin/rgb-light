"""Bounded passive timing and digital dwell for acknowledged RGB commands.

No age refresh, hidden device probes, unsigned calibration, new file, or
scheduler decision. A book belongs to one music session / proxy link.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
from math import ceil, isfinite

from send_policy import packet_bin
from spatial_dwell_025 import shape

COMPAT=1
RECENT_S=300.
PREVIOUS_SHORT_S=.012
NEWEST_LIMIT_S=30.
MIN_SAMPLES=24
TAIL_COMPACT_FLOOR=.280
TAIL_RESTORE_FLOOR=.120
THRESHOLDS_MS=(350,500,800)

def number(x):
    return type(x) in (int,float) and isfinite(x)

def nearest(values,p):
    return values[max(0,ceil(p*len(values))-1)]

def _ms(x):
    return round(x*1000,3)

@dataclass(frozen=True)
class Sample:
    at: float
    cost: float
    route: str
    runs: int
    epoch: int | None

class AckEvidence:
    def __init__(self):
        self.samples=defaultdict(lambda:deque(maxlen=96))
        self.previous=None
        self.failure_count=0

    def observe(self, route, runs, sent, at, epoch, *, confirmed=True):
        prev=self.previous
        if (not confirmed or route not in ("fill","bulk","native","color")
                or not all(number(x) for x in (sent,at)) or not .0005<=at-sent<=30.):
            self.invalidate(at)
            return None
        if route=="bulk" and (type(runs) is not int or not 1<=runs<=200):
            self.invalidate(at)
            return None
        if prev is not None and sent<prev.at-.000001:
            self.invalidate(at)
            return None
        bucket=route
        gap=sent-prev.at if prev is not None else None
        if route=="bulk":
            bucket=f"bulk_{packet_bin(runs)}"
        elif route=="fill":
            if prev is None or gap>1.25:
                bucket="fill_after_idle"
            elif prev.route=="native":
                bucket="fill_after_native"
            elif prev.route=="bulk":
                bucket=("fill_after_compact" if packet_bin(prev.runs)==1 else "fill_after_large") if gap<=PREVIOUS_SHORT_S else "fill_bulk_delayed"
            else:
                bucket="fill_regular"
        sample=Sample(at,at-sent,route,runs if type(runs) is int else 0,epoch if type(epoch) is int else None)
        self.samples[bucket].append(sample)
        self.previous=sample
        return {"bucket":bucket,"previous":prev.route if prev else None,
                "previous_gap_ms":_ms(max(0.,gap)) if gap is not None else None}

    def invalidate(self, at=None):
        # A failed/unknown transaction may coincide with a reconnect. Do
        # not use evidence predating it to classify a new controller state.
        self.samples.clear()
        self.previous=None
        self.failure_count+=1

    def recent(self,key,now):
        if not number(now):return ()
        return tuple(x for x in self.samples.get(key,()) if 0<=now-x.at<=RECENT_S)

    def envelope(self,now):
        """Experimental planning estimate, not a confidence guarantee.
        Never use ordinary fills as a substitute for the measured recovery lane.
        """
        comp=self.recent("bulk_1",now);ret=self.recent("fill_after_compact",now)
        if min(len(comp),len(ret))<MIN_SAMPLES:
            return {"phase":"cold","reason":"sample_count","compact_n":len(comp),"restore_n":len(ret)}
        if max(now-comp[-1].at,now-ret[-1].at)>NEWEST_LIMIT_S:
            return {"phase":"cold","reason":"stale_recent_lane","compact_n":len(comp),"restore_n":len(ret)}
        # Floors chosen above the 0.2.5 observed .262/.108 tails, plus
        # an explicit margin above the newest rolling maximum. No fast
        # estimate may weaken the normal Policy.deadline.
        bc=max(TAIL_COMPACT_FLOOR,max(x.cost for x in comp)+.018)
        rf=max(TAIL_RESTORE_FLOOR,max(x.cost for x in ret)+.012)
        if bc>.360 or rf>.160:
            return {"phase":"cold","reason":"slow_tail","compact_n":len(comp),"restore_n":len(ret)}
        return {"phase":"warm","reason":"recent_both_lanes","compact_n":len(comp),"restore_n":len(ret),
                "compact_s":bc,"recovery_s":rf}

    def snapshot(self,now):
        rows={}
        for key in sorted(self.samples):
            fresh=self.recent(key,now)
            if not fresh:continue
            times=sorted(s.cost for s in fresh)
            exact={}
            if key.startswith("bulk_"):
                for s in fresh:exact[str(s.runs)]=exact.get(str(s.runs),0)+1
            rows[key]={"n":len(times),"p50_ms":_ms(nearest(times,.50)),
                       "p95_ms":_ms(nearest(times,.95)),"max_ms":_ms(times[-1]),
                       "age_s":round(now-fresh[-1].at,3),"last_epoch":fresh[-1].epoch}
            if exact:rows[key]["exact_runs"]=exact
        return {"schema":COMPAT,"source":"current_session_ack","scope":"current_session_only",
                "unknown_transactions":self.failure_count,"buckets":rows,**self.envelope(now)}

def mask_at_ack(rle):
    if type(rle) is not list or not 2<=len(rle)<=14:return None
    flat=[]
    for r in rle:
        if type(r) not in (list,tuple) or len(r)!=2 or type(r[0]) is not int or not 0<r[0]<=200 or len(flat)+r[0]>200:
            return None
        flat.extend([r[1]]*r[0])
    s=shape(flat)
    return s.blue if s is not None else None

class Spans:
    """Time-weighted software state intervals, not optical observations."""
    def __init__(self):
        self.starts={"multi":None,"same_geometry":None}
        self.state={"multi":None,"same_geometry":None}
        self.done={k:{"spans":0,"total_s":0.,"max_s":0.,
                      "at_least":{ms:[0,0.] for ms in THRESHOLDS_MS}} for k in self.starts}

    def _bump(self,res,d):
        if d<=0:return
        res["spans"]+=1
        res["total_s"]+=d
        res["max_s"]=max(res["max_s"],d)
        for k,v in res["at_least"].items():
            if d+1e-9>=k/1000:
                v[0]+=1;v[1]+=d

    def update(self,at,cls=None,rle=None,epoch=None):
        if not number(at):return
        exact=mask_at_ack(rle) if cls=="multi-lit" and type(epoch) is int else None
        wants={"multi":("multi",epoch) if cls=="multi-lit" and type(epoch) is int else None,
               "same_geometry":(exact,epoch) if exact is not None else None}
        for k,target in wants.items():
            if target==self.state[k]:continue
            old=self.starts[k]
            if old is not None and at<old:continue
            if old is not None:self._bump(self.done[k],at-old)
            self.starts[k]=at if target is not None else None
            self.state[k]=target

    def snapshot(self,now):
        rows={}
        for k,stat in self.done.items():
            a=stat["at_least"]; end=self.starts[k]
            rows[k]={"spans":stat["spans"],"total_ms":_ms(stat["total_s"]),
                     "max_ms":_ms(stat["max_s"]),
                     "at_least_ms":{str(x):{"n":v[0],"dwell_ms":_ms(v[1])} for x,v in a.items()},
                     "current_ms":_ms(max(0.,now-end)) if end is not None and number(now) else None}
        return {"basis":"successful software ACK, no optical calibration", "completed":rows}
