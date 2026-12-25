"""Natural current-link validation and diagnostic-only expired ACK archive.

The validator never authorizes or sends a packet. Historic timings remain
historical, even after matching current-link observations. Archived rows >12h
are only counted as diagnostics; no scheduler entrypoint consumes them.
"""
from collections import deque, defaultdict
from historical_ack_0219 import (
    AGE, MAX_ROWS, MAX_PENDING, MAX_PER, MIN_N, Recorder, valid, clean,
    stream, key, number, integer, gap_class,
)
from ack_classes_0218 import context
from passive_timing_0214 import identity
from spatial_dwell_025 import ordinary

ARCHIVE_AGE = 7*24*3600.
CURRENT_AGE = 30.
MAX_CURRENT = 256
DIRECT_MIN = 3
EXACT_MIN = MIN_N

def archive_clean(rows, device, now):
    """Same strict format/device/receipt continuity as fresh storage.
    Distinct TTL and bounded rows; never call legacy qualify on this output.
    """
    if not identity(device) or not number(now) or type(rows) is not list or len(rows)>MAX_ROWS+MAX_PENDING:
        raise ValueError("invalid bounded diagnostic archive")
    seen={}
    for row in rows:
        if not valid(row,device,now):raise ValueError("invalid archive ACK")
        k=key(row["receipt"])
        if k in seen and seen[k]!=row:raise ValueError("conflicting archive receipt")
        seen[k]=row
    # Validate each stream across the entire retained archive, not just 12h.
    retained=[r for r in seen.values() if now-r["at"]<=ARCHIVE_AGE]
    tracks=defaultdict(list)
    for row in retained:tracks[stream(row["receipt"])].append(row["receipt"])
    for records in tracks.values():
        last=-1
        for r in sorted(records,key=lambda x:x["before"]):
            if r["before"]<last:raise ValueError("overlapping archive receipts")
            last=r["after"]
    groups=defaultdict(list)
    for r in sorted(retained,key=lambda x:x["at"]):
        kind=gap_class(r["gap"]) if r["route"]=="return" else r["route"]
        groups[(r["route"],kind,r["runs"],r["brightness"])].append(r)
    # Reserve independent bounded old/fresh per bucket rather than allowing
    # a dense recent session to erase the prior diagnostic sample entirely.
    selected=[]
    for bucket in groups.values():
        old=[r for r in bucket if now-r["at"]>AGE]
        fresh=[r for r in bucket if now-r["at"]<=AGE]
        selected.extend(old[-MAX_PER//2:]);selected.extend(fresh[-MAX_PER//2:])
    old=[r for r in selected if now-r["at"]>AGE]
    fresh=[r for r in selected if now-r["at"]<=AGE]
    return sorted(sorted(old,key=lambda x:x["at"])[-MAX_ROWS//2:]+
                  sorted(fresh,key=lambda x:x["at"])[-MAX_ROWS//2:],key=lambda x:x["at"])

def archive_summary(rows, device, now):
    old=[r for r in archive_clean(rows,device,now) if now-r["at"]>AGE]
    return dict(expired_n=len(old),ttl_s=ARCHIVE_AGE,eligible_n=0,authority=False,
                reason="older_than_12h_diagnostic_only",
                oldest_age_s=max((now-r["at"] for r in old),default=None),
                newest_age_s=min((now-r["at"] for r in old),default=None))

def ordinary_source(f):
    """Call only at frame generation, before telemetry cue truncation."""
    return (ordinary(f) and not any(f.get(k) for k in
            ("ai_crest","ai_downbeat","ai_entry","ai_snare","accepted",
             "impact","drum","onset","lit","whole","hold","reserve_bass")))

def _ordinary(ctx):
    return (type(ctx) is dict and ctx.get("natural_ordinary_source") is True
            and ordinary_source(ctx.get("cues")) and number(ctx.get("generation_s")))

class NaturalValidation:
    """Observe *only* existing ordinary C acknowledgements, never synthesize a
    return. Mono/same-count validation does not prove independent C cadence.
    The caller clears on map/stale/unmapped, failure, disable and close.
    """
    def __init__(self,device):
        self.device=device;self.recorder=Recorder(device);self.rows=deque(maxlen=MAX_CURRENT)
        self.binding=None;self.last_wall=None;self.revision=0
    def clear(self):
        self.rows.clear();self.recorder.clear();self.binding=None;self.last_wall=None
        self.revision+=1
    def failure(self):
        self.clear();self.recorder.failure()
    def observe(self,ctx,route,runs,bri,sent,ack,wall,session,receipt,*,confirmed=True):
        ident=context(ctx,session,bri)
        eligible=_ordinary(ctx)
        generated=ctx.get("generation_s") if type(ctx) is dict else None
        eligible=eligible and number(sent) and number(generated) and 0<=sent-generated<=.20
        before=self.recorder.after;old_stream=self.recorder.stream
        if (not eligible or ident is None or
                not number(sent) or not number(ack) or
                (self.last_wall is not None and (not number(wall) or wall<self.last_wall or wall-self.last_wall>CURRENT_AGE)) or
                (self.binding is not None and self.binding!=ident)):
            self.clear()
        row=self.recorder.observe(ctx if eligible else {},route,runs,bri,sent,ack,wall,session,receipt,confirmed=confirmed)
        broken=(old_stream is not None and (self.recorder.stream!=old_stream or before!=receipt.get("before",None))) if type(receipt) is dict else True
        if broken or row is None or self.recorder.blocked:
            self.rows.clear();self.binding=None;self.revision+=1
        if row is not None and eligible and not self.recorder.blocked:
            self.binding=ident;self.last_wall=wall
            self.rows.append(row)
            while self.rows and wall-self.rows[0]["at"]>CURRENT_AGE:self.rows.popleft()
        return row
    def status(self, history, now):
        current=[r for r in self.rows if number(now) and 0<=now-r["at"]<=CURRENT_AGE]
        if not current or not number(now) or self.last_wall>now:
            return dict(status="waiting_for_ordinary_ack",ordinary_n=0,advisory=[],expires_at=None,authority=False)
        try:fresh=clean(history,self.device,now)
        except (TypeError,ValueError):
            return dict(status="history_invalid",ordinary_n=len(current),advisory=[],expires_at=None,authority=False)
        # Never satisfy history coverage using current-session samples; they
        # remain separate independent observations, split by link-generation.
        current_keys={key(r["receipt"]) for r in current}
        fresh=[r for r in fresh if stream(r["receipt"])!=self.recorder.stream and key(r["receipt"]) not in current_keys]
        bri=self.binding[-1];fresh=[r for r in fresh if r["brightness"]==bri]
        direct=[r for r in current if r["route"]=="direct"]
        historic_direct=[r for r in fresh if r["route"]=="direct"]
        estimates=[]
        if len(direct)>=DIRECT_MIN:
            for runs in sorted({r["runs"] for r in fresh if r["route"]=="entry" and 2<=r["runs"]<=14}):
                entries=[r for r in fresh if r["route"]=="entry" and r["runs"]==runs]
                current_entries=[r for r in current if r["route"]=="entry" and r["runs"]==runs]
                if len(entries)<EXACT_MIN:continue
                extra=[r for r in fresh+current if r["route"]=="bulk" and r["runs"]==runs]
                for gc in ("rapid","delayed"):
                    old=[r for r in fresh if r["route"]=="return" and r["runs"]==runs and gap_class(r["gap"])==gc]
                    cr=[r for r in current if r["route"]=="return" and r["runs"]==runs and gap_class(r["gap"])==gc]
                    if len(old)<EXACT_MIN:continue
                    # Distinguish genuinely rapid from delayed. Delayed rows
                    # within a broad class aren't interchangeable: narrow
                    # 50ms exact observed intervals, then compare only matching
                    # bucket, never interpolate an unobserved gap.
                    buckets=sorted({0 if gc=="rapid" else int(r["gap"]/.05+.5) for r in old})
                    for bucket in buckets:
                        def lane(r):return gc=="rapid" or int(r["gap"]/.05+.5)==bucket
                        ret=[r for r in old if lane(r)];now_ret=[r for r in cr if lane(r)]
                        if len(ret)<EXACT_MIN:continue
                        for eb in sorted({int(r["gap"]/.05+.5) for r in entries}):
                            entry=[r for r in entries if int(r["gap"]/.05+.5)==eb]
                            ce=[r for r in current_entries if int(r["gap"]/.05+.5)==eb]
                            if len(entry)<EXACT_MIN:continue
                            # Bounds incorporate every same-run entry and any
                            # standalone bulk, never ignore a slower known lane.
                            en=max(r["cost"] for r in entries+current_entries+extra)+.040
                            re=max(r["cost"] for r in old+cr)+.045
                            di=max(r["cost"] for r in direct+historic_direct)+.010
                            matching=bool(ce and now_ret and
                                          any(min(x["gap"] for x in entry)-1e-9<=r["gap"]<=max(x["gap"] for x in entry)+1e-9 for r in ce) and
                                          any(min(x["gap"] for x in ret)-1e-9<=r["gap"]<=max(x["gap"] for x in ret)+1e-9 for r in now_ret))
                            expires=min([r["at"]+AGE for r in entry+ret]+
                                        [r["at"]+CURRENT_AGE for r in direct+ce+now_ret])
                            estimates.append(dict(runs=runs,brightness=bri,return_gap_class=gc,gap_bucket=bucket,
                                   entry_gap_min_s=min(r["gap"] for r in entry),entry_gap_max_s=max(r["gap"] for r in entry),
                                   gap_min_s=min(r["gap"] for r in ret),gap_max_s=max(r["gap"] for r in ret),
                                   history_entry_n=len(entry),history_return_n=len(ret),current_direct_n=len(direct),
                                   current_entry_n=len(ce),current_return_n=len(now_ret),current_link_match=matching,
                                   entry_bound_s=en,return_bound_s=re,direct_bound_s=di,
                                   eligible_for_preplanning_only=True,authority=False,expires_at=expires))
        status=("insufficient_current_direct" if len(direct)<DIRECT_MIN else "waiting_for_qualified_history"
                if not estimates else "route_observed_advisory" if any(e["current_link_match"] for e in estimates)
                else "history_preplanning_only")
        expiry=min([r["at"]+CURRENT_AGE for r in current]+[e["expires_at"] for e in estimates])
        return dict(status=status,ordinary_n=len(current),advisory=estimates,expires_at=expiry,authority=False)
