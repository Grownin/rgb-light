"""Clock hints from MPRIS; audio fingerprint remains the authority.

No I/O, no radio and no player commands. A lost match means HOLD (no new
frame), never permission to synthesize events from media metadata alone.
All positions in seconds except fingerprint indices (centiseconds).
"""
from collections import deque
from dataclasses import dataclass
import math
import re

MAX_AGE=.70
UID=re.compile(r"[0-9a-f]{64}-[0-9]+")
WINDOW=128


def number(x):
    return type(x) in (int,float) and math.isfinite(x)


@dataclass(frozen=True)
class Anchor:
    epoch: int
    identity: tuple | None
    state: str
    position: float | None
    duration: float | None
    stamp: float
    reason: str

    @property
    def uid(self):
        return self.identity[2] if self.identity else None

    def expected(self,now):
        if (self.state!="Playing" or self.identity is None or self.position is None
                or self.duration is None or not number(now) or not 0<=now-self.stamp<=MAX_AGE):
            return None
        return self.position+now-self.stamp

    def usable(self,now):
        p=self.expected(now)
        return p is not None and 0<=p<self.duration


class AnchorObserver:
    """Validate one owner/track/UID and invalidate in-flight work on discontinuity."""
    def __init__(self):
        self.last=None
        self.epoch=0
        self.stagnant_since=None
        self.last_raw=None

    def observe(self,owner,uid,props,stamp):
        props=props if isinstance(props,dict) else {}
        meta=props.get("Metadata")
        meta=meta if isinstance(meta,dict) else {}
        trackid=meta.get("mpris:trackid")
        identity=(owner,trackid,uid) if (isinstance(owner,str) and owner.startswith(":")
            and isinstance(trackid,str) and trackid.startswith("/") and not trackid.endswith("/NoTrack")
            and isinstance(uid,str) and UID.fullmatch(uid)) else None
        state=props.get("PlaybackStatus")
        if state not in ("Playing","Paused","Stopped"):state="Unavailable"
        pos,length,rate=props.get("Position"),meta.get("mpris:length"),props.get("Rate")
        # MPRIS Position/length are signed microseconds; do not accept booleans,
        # guessed fractional timestamps, malformed rate or a different duration.
        duration=length/1e6 if type(length) is int and 0<length<=24*3600*1000000 else None
        position=pos/1e6 if type(pos) is int and pos>=0 else None
        if identity is not None and duration is not None:
            mapped_duration=int(uid.rsplit("-",1)[1])/8000
            if abs(duration-mapped_duration)>2:identity=None
        raw_position=position
        valid=bool(identity and duration is not None and position is not None
                   and position<=duration+.25 and number(rate) and abs(rate-1.)<.001)
        if not valid:position=None
        prev=self.last
        reason="update"
        if not number(stamp):stamp=prev.stamp if prev else 0.;position=None;state="Unavailable"
        if prev is None or prev.identity!=identity:
            reason="track";self.stagnant_since=None
        elif stamp<prev.stamp or stamp-prev.stamp>MAX_AGE:
            reason="clock-gap";self.stagnant_since=None
        elif state!=prev.state:
            reason=state.lower();self.stagnant_since=None
        elif position is not None and state=="Playing" and prev.position is not None and prev.state=="Playing":
            dt=stamp-prev.stamp
            if abs(position-prev.position-dt)>.30:
                reason="seek";self.stagnant_since=None
            elif position<=prev.position+.005:
                if self.stagnant_since is None:self.stagnant_since=prev.stamp
                if stamp-self.stagnant_since>.45:position=None;reason="position-stale"
            else:self.stagnant_since=None
        if (state=="Playing" and position is not None and prev is not None and prev.identity==identity
                and prev.state=="Playing" and self.last_raw is not None and abs(position-self.last_raw)<=.005
                and self.stagnant_since is not None and stamp-self.stagnant_since>.45):
            position=None
            if prev.position is not None:reason="position-stale"
        elif self.last_raw!=raw_position:
            self.stagnant_since=None
        self.last_raw=raw_position
        if prev is not None and reason=="update" and (prev.position is None)!=(position is None):
            reason="position-restored" if position is not None else "position-unavailable"
        if reason!="update" or prev is None:self.epoch+=1
        self.last=Anchor(self.epoch,identity,state,position,duration,stamp,reason)
        return self.last

    def invalidate(self,reason,stamp,state=None):
        """Asynchronous read-only Seeked/PropertiesChanged invalidation."""
        prev=self.last
        self.epoch+=1;self.stagnant_since=None;self.last_raw=None
        self.last=Anchor(self.epoch,prev.identity if prev else None,
                         state or (prev.state if prev else "Unavailable"),None,
                         prev.duration if prev else None,stamp,reason)
        return self.last

    def unavailable(self,stamp):
        return self.observe(None,None,{},stamp)


@dataclass(frozen=True)
class LockResult:
    position: float | None
    state: str
    reason: str
    expected: float | None
    quality: float | None
    offset: float | None
    reacquired: bool=False

    def diagnostic(self,anchor,now):
        return {"state":self.state,"reason":self.reason,"raw_position":self.position,
                "mpris_position":round(self.expected,3) if self.expected is not None else None,
                "capture_offset_ms":round(self.offset*1000,1) if self.offset is not None else None,
                "quality_pct":round(100*self.quality,1) if self.quality is not None else None,
                "anchor_age_ms":round(max(0,now-anchor.stamp)*1000,1) if anchor is not None else None,
                "anchor_epoch":anchor.epoch if anchor is not None else None,
                "reacquired":self.reacquired}


class AnchoredMatcher:
    """Reuse historical fingerprint matcher for first proof, bounded local
    fingerprint search after loss on the same proven identity. Audio silence
    and mismatch never advance the mapped musical cue cursor.
    """
    def __init__(self,tracker):
        from pilot_sync import corr,differences
        self.tracker=tracker
        self.corr=corr;self.diffs=differences
        self.history=deque(maxlen=WINDOW)
        self.env=type(tracker.env)()
        self.identity=self.verified=None
        self.epoch=None
        self.epoch_verified=False
        self.silence_proof=False
        self.pos=None;self.phase=0;self.offset=None;self.confidence=None
        self.last_at=None;self.wait=0;self.check_wait=0;self.pending=None
        self.seq=0
        self.miss_reason="new-track"

    def _clear(self,*,identity_change=False):
        self.silence_proof=False  # capture-gap/seek/stop cannot inherit silence evidence
        self.pos=None;self.confidence=None;self.history.clear()
        self.env=type(self.tracker.env)();self.pending=None;self.wait=0;self.check_wait=0
        self.last_at=None
        if identity_change:self.verified=None;self.offset=None

    def _raw(self,p,phase):return (p+.25*phase)/100

    def _result(self,position,state,reason,expected,reacquired=False):
        return LockResult(position,state,reason,expected,self.confidence,self.offset,reacquired)

    def _commit(self,p,phase,q,expected,*,reacquired):
        raw=self._raw(p,phase);diff=expected-raw
        self.pos=p;self.phase=phase;self.confidence=q
        self.tracker.reference=self.tracker.phases[phase]
        self.tracker.phase=phase;self.tracker.confidence=q
        self.verified=self.identity;self.epoch_verified=True;self.silence_proof=True;self.pending=None;self.wait=0;self.check_wait=4
        if self.offset is None:self.offset=diff
        elif q>=.91 and -.25<=diff<=1.25:
            # MPRIS is only a slow locality hint, never a direct cue clock.
            self.offset += max(-.025,min(.025,.10*(diff-self.offset)))
        return self._result(raw,"locked","fingerprint" if reacquired else "tracking",expected,reacquired)

    def _metric(self,live,onset,ref,p):
        cut=ref[p-len(live):p]
        if len(cut)!=len(live):return -1.
        return .55*self.corr(onset,self.diffs(cut))+.45*self.corr(live,cut)

    def _local(self,live,center,radius):
        # Coarse scan then refine a few high-scoring local alternatives.
        if len(live)<64 or max(live)-min(live)<8:return None
        onset=self.diffs(live)
        coarse=[]
        for phase,ref in enumerate(self.tracker.phases):
            lo=max(len(live),center-radius);hi=min(len(ref),center+radius)
            for p in range(lo,hi+1,2):
                coarse.append((self._metric(live,onset,ref,p),p,phase))
        if not coarse:return None
        candidates=sorted(coarse,reverse=True)
        centers=[]
        for item in candidates:
            if len(centers)>=5:break
            if all(abs(item[1]-other[1])>4 for other in centers):centers.append(item)
        if not centers:return None
        for _,p,phase in centers:
            ref=self.tracker.phases[phase]
            for t in range(max(len(live),p-2),min(len(ref),p+2)+1):
                coarse.append((self._metric(live,onset,ref,t),t,phase))
        q,p,phase=max(coarse)
        second=max((x for x,t,_ in coarse if abs(t-p)>4),default=-1.)
        if q-second<.026:return None
        # Agreement of the most recent 160ms is necessary too; a previous
        # correct passage doesn't authorize frames for new wrong audio.
        tail=self.tracker.phases[phase][p-16:p]
        if self.corr(live[-16:],tail)<.55:return None
        return q,p,phase

    def feed(self,pcm,anchor,now):
        if anchor is None:
            self._clear();self.epoch=None
            return self._result(None,"waiting","missing-anchor",None)
        if self.identity!=anchor.identity or self.epoch!=anchor.epoch:
            changed=self.identity!=anchor.identity
            self._clear(identity_change=changed)
            self.identity=anchor.identity;self.epoch=anchor.epoch
            self.epoch_verified=False
            self.miss_reason=anchor.reason if anchor.reason!="update" else "anchor-epoch"
        expected=anchor.expected(now)
        if expected is None:
            self._clear()
            reason=anchor.state.lower() if anchor.state!="Playing" else "stale-anchor"
            return self._result(None,"hold",reason,None)
        if expected>=anchor.duration:
            self._clear()
            return self._result(None,"end","end-of-track",expected)
        if not pcm or len(pcm)%80 or len(pcm)>640:
            self._clear();self.miss_reason="bad-pcm"
            return self._result(None,"hold","bad-pcm",expected)
        if self.last_at is not None and (now<self.last_at or now-self.last_at>.24):
            self._clear();self.miss_reason="capture-gap"
        self.last_at=now
        chunk=[self.env.tick(pcm[i:i+80]) for i in range(0,len(pcm),80)]
        self.seq+=len(chunk)
        self.history.extend(chunk)
        live=list(self.history)
        if max(chunk)<32:
            self.pos=None;self.confidence=None;self.pending=None;self.wait=0
            self.miss_reason="quiet"
            return self._result(None,"hold","quiet",expected)
        if self.pos is not None:
            ref=self.tracker.phases[self.phase];end=self.pos+len(chunk)
            raw=self._raw(end,self.phase)
            error=raw-(expected-(self.offset or 0.))
            tail=self.corr(live[-16:],ref[end-16:end]) if 16<=end<=len(ref) else -1.
            if abs(error)<=.42 and tail>=.48:
                self.check_wait-=1
                if self.check_wait>0:
                    self.pos=end
                    return self._result(raw,"locked","tracking",expected)
                self.tracker.reference=ref
                q,p=self.tracker.refine(live[-64:],end,2)
                if p is not None and q>=.73 and abs(self._raw(p,self.phase)-(expected-(self.offset or 0.)))<=.42:
                    return self._commit(p,self.phase,q,expected,reacquired=False)
                self.miss_reason="weak-correlation"
            else:self.miss_reason="position-disagreement" if abs(error)>.42 else "weak-tail"
            self.pos=None;self.confidence=None;self.pending=None;self.wait=0
        # Nonquiet input without current tracking is contrary evidence.
        # Silence continuity requires a fresh successful acoustic commit.
        self.silence_proof=False
        self.wait=max(0,self.wait-1)
        if self.wait:
            return self._result(None,"reacquire" if self.verified==self.identity else "acquire",self.miss_reason,expected)
        # Local re-lock only for the same owner + track ID + exact UID which
        # was globally fingerprinted earlier. Require two consistent checks
        # with fresh samples, not an absolute MPRIS position alone.
        if self.verified==self.identity and len(live)>=64:
            n=80 if not self.epoch_verified or self.miss_reason in ("seek","playing","clock-gap","position-restored","capture-gap","anchor-epoch") else 64
            if len(live)>=n:
                center=round(100*(expected-(self.offset or 0.)))
                result=self._local(live[-n:],center,60 if n==80 else 45)
                if result is not None:
                    q,p,phase=result
                    if q>=(.965 if n==80 else .935):
                        previous=self.pending
                        self.pending=(p,phase,self.seq)
                        if previous is not None and self.seq>previous[2] and abs((p-previous[0])-(self.seq-previous[2]))<=3:
                            return self._commit(p,phase,q,expected,reacquired=True)
                        self.wait=1
                        return self._result(None,"reacquire","confirm-local",expected)
                self.pending=None
        # Full 1.28-second fingerprint remains mandatory for a new source,
        # and is the fallback if the local search cannot establish uniqueness.
        if len(live)>=WINDOW:
            p=self.tracker.acquire(live)
            if p is not None:
                phase,q=self.tracker.phase,self.tracker.confidence
                diff=expected-self._raw(p,phase)
                if -.25<=diff<=1.25:
                    return self._commit(p,phase,q,expected,reacquired=True)
            self.wait=4
        else:self.wait=1
        return self._result(None,"reacquire" if self.verified==self.identity else "acquire",self.miss_reason,expected)


def anchor_allows(context,anchor,now):
    """Pure final gate, independent of the optional radio scheduler."""
    return bool(type(context) is dict and anchor is not None and
                type(context.get("sync_anchor_epoch")) is int and
                context["sync_anchor_epoch"]==anchor.epoch and
                context.get("sync_anchor_uid")==anchor.uid and anchor.usable(now))
