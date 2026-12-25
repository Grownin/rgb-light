"""Read-only, current-session timing from genuine transport ACK receipts.

No calibration, persistence, qualification, or scheduler authority.  A bounded
rolling window is scoped to one actual device/link/generation.  Any failed or
unverified request discards the window rather than understating slow tails.
"""
from collections import deque,defaultdict
from math import ceil,isfinite
from passive_timing_0214 import valid_receipt
from map_io_0216 import UID

AGE=300.
MAX_ROWS=1024
MIN_N=24
MAX_GAP=1.25

def number(x):return type(x) in (float,int) and isfinite(x)
def uint(x):return type(x) is int and 0<=x<2**64
def group(n):
    return "1" if n==1 else "2–3" if n<=3 else "4–8" if n<=8 else "9–14" if n<=14 else "15–28" if n<=28 else ">28"

def context(ctx,session,brightness):
    if type(ctx) is not dict or type(session) is not str or not 0<len(session)<=64:return None
    name=ctx.get("track");uid=ctx.get("map_uid");cues=ctx.get("cues")
    if (type(name) is not str or not 0<len(name)<=512 or not name.startswith("C · AI · ")
            or type(uid) is not str or not UID.fullmatch(uid) or type(cues) is not dict
            or cues.get("mapped") is not True or type(brightness) is not int or not 0<=brightness<=100):
        return None
    ep=ctx.get("map_epoch")
    if not uint(ep):
        # Planner-off fallback still uses the producer's exact recording epoch.
        ledger=ctx.get("cue_ledger_epoch")
        if type(ledger) not in (tuple,list) or len(ledger)!=2 or ledger[0] not in ((name,uid),[name,uid]) or not uint(ledger[1]):return None
        ep=ledger[1]
    anchor=ctx.get("sync_generation")
    aid=ctx.get("sync_anchor_uid")
    if anchor is not None and not uint(anchor):return None
    if aid is not None and aid!=uid:return None
    return (session,name,uid,ep,anchor,aid,brightness)

class AckClasses:
    def __init__(self):
        self.rows=deque(maxlen=MAX_ROWS);self.stream=None;self.after=None;self.previous=None
        self.invalid=0;self.resets=0;self.session=None
    def break_chain(self):self.previous=None
    def failure(self):
        self.rows.clear();self.previous=None;self.invalid+=1
    def observe(self,ctx,route,runs,brightness,sent,ack,session,receipt,*,confirmed=True):
        # Unknown routes/receipt can't prove continuity; do not treat them as
        # fill or return, even when ordinary proxy reports HTTP success.
        if (confirmed is not True or type(receipt) is not dict
                or not valid_receipt(receipt,receipt.get("device"))
                or not number(sent) or not number(ack) or not 0<=sent<=ack
                or not (.020 if route=="bulk" else .005)<=ack-sent<=30):
            self.failure();return
        if type(session) is not str or not 0<len(session)<=64:
            self.failure();return
        stream=(receipt["device"],receipt["link"],receipt["generation"])
        if self.session!=session or self.stream!=stream:
            self.rows.clear();self.previous=None;self.after=None;self.stream=stream;self.session=session;self.resets+=1
        if self.after is not None and receipt["before"]<self.after:
            # Stale/duplicated receipts cannot replay stats or move backwards.
            self.previous=None;self.invalid+=1;return
        continuous=self.after is not None and receipt["before"]==self.after
        if not continuous:
            if self.after is not None:self.rows.clear()
            self.previous=None
        self.after=receipt["after"]
        ident=context(ctx,session,brightness)
        if (ident is None or route not in ("fill","bulk") or type(runs) is not int
                or not 1<=runs<=200 or (route=="fill" and runs!=1)):
            self.previous=None;return
        prev=self.previous
        same=continuous and prev is not None and ident==prev[0] and 0<=sent-prev[3]<=MAX_GAP
        gap=sent-prev[3] if same else None
        if route=="bulk":
            category="entry" if same and prev[1]=="fill" else "bulk"
            n=runs
        elif same and prev[1]=="bulk":
            category="return";n=prev[2]
        elif same and prev[1]=="fill":
            category="direct";n=1
        else:
            category="fill";n=1
        if prev is not None and sent<prev[3]:
            self.failure();return
        self.previous=(ident,route,runs,ack)
        self.rows.append((ack,category,n,ack-sent,brightness,gap))
        self._prune(ack)
    def _prune(self,now):
        while self.rows and now-self.rows[0][0]>AGE:self.rows.popleft()
    def snapshot(self,now):
        buckets=defaultdict(list);exact=defaultdict(list)
        if number(now):
            self._prune(now)
            for at,category,n,elapsed,bri,gap in self.rows:
                if 0<=now-at<=AGE:
                    row=(elapsed,at,bri,gap)
                    buckets[(category,group(n))].append(row);exact[(category,n)].append(row)
        def describe(rows):
            values=sorted(r[0] for r in rows);n=len(values);maximum=values[-1]
            out=dict(n=n,max_ms=round(maximum*1000,3),age_s=round(now-max(r[1] for r in rows),3),
                     brightness_levels=sorted({r[2] for r in rows}),enough_samples=n>=MIN_N)
            if n>=MIN_N:
                p95=values[ceil(.95*n)-1]
                out["p95_ms"]=round(p95*1000,3)
                out["max_guard_ms"]=round(max(maximum,p95)*1000,3)
            else:out.update(p95_ms=None,max_guard_ms=None)
            if all(r[3] is not None for r in rows):out["gap_max_ms"]=round(max(r[3] for r in rows)*1000,3)
            return out
        def format_rows(items):
            out={}
            for (category,n),rows in items.items():out.setdefault(category,{})[str(n)]=describe(rows)
            return out
        return dict(schema=1,source="current-session-validated-transport-receipt",authority=False,
                    window_s=AGE,min_samples=MIN_N,invalid_receipts=self.invalid,stream_resets=self.resets,
                    exact_runs=format_rows(exact),grouped_runs=format_rows(buckets),
                    scope="host acknowledgement only; not optical output or scheduling permission")
