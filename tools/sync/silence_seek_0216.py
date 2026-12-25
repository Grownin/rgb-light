"""Derived silent spans and queue/seek decision aid; no live I/O or new audio.

Call derive_mask only with an exact validated sidecar plus its matching C map.
The existing source and map identity/hash gates remain the authority. Missing,
recovered DC-corrected, or malformed evidence NEVER becomes silence evidence.
A position hint is never authority to render. This module does not replace
the sender's epoch/lock/stop gates, create frames, powers, or alter brightness.
"""
from bisect import bisect_left,bisect_right
from dataclasses import dataclass
from math import isfinite
from struct import iter_unpack
import re
from primary_analysis import RATE,HOP,EXTRACTOR,LEVEL_COLUMNS,NULL_I16,validate_table

UID=re.compile(r"[0-9a-f]{64}-[1-9][0-9]{0,11}\Z")
ACTIVITY=(("signal_evidence",1),("amplitude_attacks_trailing_1s",1))
# Peak is maximum absolute sample over BOTH channels, not mix average, stereo
# pan or silence labels. At 0.1dB precision, -70.1 is strictly below -70.
MAX_DB10=-701
MIN_S=10
EDGE_S=.5
VARIANTS=frozenset(("htdemucs6-r1","htdemucs6-long-r1"))

def _valid_uid(uid):return type(uid) is str and bool(UID.fullmatch(uid))
def _number(x):return type(x) in (int,float) and isfinite(x)

@dataclass(frozen=True)
class SilentSpan:
    # Raw table-run sample boundaries and protected interior.
    raw_start:int
    raw_end:int
    start:int
    end:int

@dataclass(frozen=True)
class SilencePlan:
    track:str
    uid:str
    samples:int
    spans:tuple[SilentSpan,...]
    starts:tuple[int,...]
    evidence:str="canonical-mix-peak-plus-quiet"
    @property
    def duration_s(self):return self.samples/RATE
    @property
    def silent_s(self):return sum(s.end-s.start for s in self.spans)/RATE
    def contains(self,uid,position_s):
        if uid!=self.uid or not _number(position_s) or not 0<=position_s<self.duration_s:return False
        # Compare seconds against exact samples without rounding into a span.
        pos=position_s*RATE;j=bisect_right(self.starts,pos)-1
        return j>=0 and self.spans[j].start<=pos<self.spans[j].end
    def contains_interval(self,uid,start_s,end_s):
        if not self.contains(uid,start_s) or not _number(end_s) or not start_s<end_s<=self.duration_s:return False
        pos=start_s*RATE;j=bisect_right(self.starts,pos)-1
        return end_s*RATE<=self.spans[j].end
    def overlaps_interval(self,uid,start_s,end_s):
        """Optional planner veto only, never permission for a wire frame.
        Future decorative lease must not extend into known silent interior.
        All ordinary epoch, identity, deadlines and mandatory gates remain.
        """
        if uid!=self.uid or not (_number(start_s) and _number(end_s)
                and 0<=start_s<end_s<=self.duration_s):return False
        lo,hi=start_s*RATE,end_s*RATE
        j=bisect_left(self.starts,hi)-1
        return j>=0 and self.spans[j].end>lo
    def coverage(self,uid,start_s,end_s):
        """(guarded_silent_seconds, remainder_seconds) for modeled ACK dwell.
        Remainder may include guarded edges or insufficient evidence, so it
        is not automatically audible. Reject invalid denominator.
        """
        if uid!=self.uid or not (_number(start_s) and _number(end_s)
                and 0<=start_s<=end_s<=self.duration_s):raise ValueError("invalid coverage")
        lo,hi=start_s*RATE,end_s*RATE
        quiet=sum(max(0,min(hi,s.end)-max(lo,s.start)) for s in self.spans)/RATE
        return quiet,max(0,end_s-start_s-quiet)

def _quiet(level,activity):
    rms,peak=level[:2]
    # With this exact extractor a pair of null digital dB values indicates
    # zero power/peak; a mismatched null, missing activity or loud transient
    # is not proof. No interpolation over gaps or quiet-but-audible bins.
    return (activity[0]==0 and (rms==peak==NULL_I16 or
            NULL_I16<rms<=peak<=MAX_DB10))

def derive_mask(track,uid,body,c_map):
    """Pure mask from already verified canonical 6s body/C map. Raises if
    identity/timebase/format is inconsistent; callers handle as no mask.
    Only complete >=10s runs admitted, .5s trimmed at BOTH edges, entire
    candidate vetoed if C Score contains any confirmed kick/accent inside.
    Original protected frame is separately veto-proof at decision time.
    """
    from neural_map import Score,validate
    if not _valid_uid(uid) or body.get("uid")!=uid or body.get("variant") not in VARIANTS or body.get("extractor")!=EXTRACTOR:
        raise ValueError("unsupported silence evidence")
    if type(track) is not str or not track or body.get("alignment",{}).get("status")!="supported":
        raise ValueError("unverified silence evidence")
    n=body["timebase"]["frames"]; t=body["timebase"]
    legacy=int(uid.rsplit("-",1)[1]); seconds=legacy/8000
    if (type(n) is not int or not 0<n<=5101*RATE or t["rate"]!=RATE or t["hop_samples"]!=HOP or
            abs(n/RATE-seconds)>.001 or body["identity"]["legacy_samples"]!=legacy):
        raise ValueError("silence clock mismatch")
    mix=body["sources"]["mix"]
    if mix["role"]!="mix" or mix["full_stereo"] is not True:raise ValueError("not canonical two-channel mix")
    levels=iter_unpack("<7h",validate_table(mix["dynamics"],n,LEVEL_COLUMNS,HOP))
    activity=iter_unpack("<2h",validate_table(mix["activity"],n,ACTIVITY,HOP))
    c=Score(validate(c_map,uid,seconds))
    hits=sorted({v[0] for v in c.kicks}|{v[0] for v in c.accents})
    # Hit positions are centiseconds. Test protected interval without float
    # by converting sample coordinates to 100x sample units.
    edge=round(EDGE_S*RATE); minimum=round(MIN_S*RATE)
    spans=[];first=None
    def add(a,b):
        a=a*HOP;b=min(n,b*HOP)
        if b-a<minimum:return
        lo=a+edge;hi=b-edge
        if hi<=lo:return
        # Do not suppress if any evidence conflicts inside the proposed
        # interior. Predicted beat-grid ticks alone cannot veto a silent span.
        j=bisect_left(hits,(lo*100+RATE-1)//RATE)
        if j<len(hits) and hits[j]*RATE<hi*100:return
        spans.append(SilentSpan(a,b,lo,hi))
    i=-1
    for i,(level,act) in enumerate(zip(levels,activity)):
        if _quiet(level,act):
            if first is None:first=i
        elif first is not None:
            add(first,i);first=None
    if first is not None:add(first,i+1)
    return SilencePlan(track,uid,n,tuple(spans),tuple(s.start for s in spans))

@dataclass(frozen=True)
class PlaybackEvidence:
    # position_s must refer to this UID. Fresh clock must be supplied by
    # validated caller, never inferred from a section name or stale samples.
    uid:str
    epoch:int
    position_s:float|None
    duration_s:float|None
    playback:str
    fresh_clock:bool
    capture:str                  # audible, quiet, missing, unknown
    proven_uid:str|None          # acoustic identity established, NOT MPRIS
    proven_epoch:int|None        # never carry proof across a discontinuity
    fingerprint_locked:bool      # current mapped position from existing gate

@dataclass(frozen=True)
class SilenceDecision:
    state:str
    veto_optional:bool
    hold:bool
    reason:str

def classify(e,plan=None,*,protected=False):
    """Advisory decision only; normal engine must retain existing gates.
    hold: no *new* frame may be scheduled (never sends black).
    veto_optional: exclude optional decorative/beat-grid-only candidates.
    Original mandatory/protected payload is never replaced; without current
    verified lock it remains held by existing sync policy, not regenerated.
    """
    if not _valid_uid(e.uid) or type(e.epoch) is not int or e.epoch<0:
        return SilenceDecision("waiting",True,True,"invalid-identity")
    if e.fresh_clock is not True:
        return SilenceDecision("waiting",True,True,"stale-clock")
    if e.playback=="paused":
        return SilenceDecision("paused",True,True,"paused")
    if e.playback=="stopped":
        return SilenceDecision("stopped",True,True,"stopped")
    if e.playback!="playing":
        return SilenceDecision("waiting",True,True,"playback-unavailable")
    proof=e.proven_uid==e.uid and type(e.proven_epoch) is int and e.proven_epoch==e.epoch
    if not proof:
        return SilenceDecision("reacquire",True,True,"new-epoch-or-unproven")
    if not (_number(e.position_s) and _number(e.duration_s) and e.duration_s>0 and e.position_s>=0
            and abs(e.duration_s-int(e.uid.rsplit("-",1)[1])/8000)<=.02):
        return SilenceDecision("waiting",True,True,"invalid-position")
    if e.position_s>=e.duration_s:
        return SilenceDecision("end",True,True,"duration-bound")
    if e.capture not in ("audible","quiet"):
        return SilenceDecision("capture-gap",True,True,"capture-unavailable")
    known=isinstance(plan,SilencePlan) and plan.contains(e.uid,e.position_s)
    if known and e.capture=="quiet":
        # If mapped and a genuinely protected original frame conflicts with
        # mask, never authorize replacing/dropping it. No lock remains HOLD.
        return SilenceDecision("mapped-silence",True,
                               not (protected and e.fingerprint_locked is True),"verified-silent-interior")
    if e.fingerprint_locked is not True:
        return SilenceDecision("reacquire",True,True,"quiet-unproven" if e.capture=="quiet" else "fingerprint-unlocked")
    # Contradictory audible input vs a silent mask: never suppress original
    # locked audio; mark diagnostic, keep existing renderer/gates authoritative.
    return SilenceDecision("active",False,False,"mask-capture-conflict" if known else "mapped-audio")

def queued_current(frame_uid,frame_epoch,e,decision):
    """Additional queue filter; does NOT replace existing post-I/O gates."""
    return (_valid_uid(e.uid) and frame_uid==e.uid and type(frame_epoch) is int and frame_epoch==e.epoch
            and e.proven_uid==e.uid and type(e.proven_epoch) is int and e.proven_epoch==e.epoch
            and e.fresh_clock is True and e.playback=="playing" and e.capture in ("audible","quiet")
            and _number(e.position_s) and _number(e.duration_s) and 0<=e.position_s<e.duration_s
            and not decision.hold and decision.state in ("active","mapped-silence")
            and e.fingerprint_locked is True)

class SilenceView:
    """Adapter on existing exact validated body loader; no new asset writes.
    Corrected recovery mix is deliberately excluded from silence evidence.
    Use .ready_plan via the usual async wrapper, not on the capture thread.
    """
    def __init__(self,root=None):
        from pilot_forms import ROOT
        from primary_cues_012 import PrimaryCueView
        from pathlib import Path
        self.root=Path(root) if root is not None else ROOT
        self._view=PrimaryCueView(self.root,plan_builder=self._build,plan_has=lambda p:bool(p.spans))
    def _build(self,track,uid,body,*,long_duration=None):
        from instrument_lab import locate_primary,read_json_file,file_digest
        from neural_map import PREFIX
        song=locate_primary(track.removeprefix(PREFIX),self.root)
        if song.uid!=uid:raise ValueError("catalog changed")
        # Independently validate the C map which is used as an additional
        # veto; the caller already checked its original signed hash.
        limit=16*1024**2
        expected=body["identity"]["maps"]["c"]
        if file_digest(song.c,limit)!=expected:raise ValueError("C map changed")
        m=read_json_file(song.c,limit,compressed=True,raw_limit=64*1024**2)
        plan=derive_mask(track,uid,body,m)
        if file_digest(song.c,limit)!=expected:raise ValueError("C map changed during compile")
        return plan
    def ready_plan(self,track,*,uid):
        from recovery_assets_0214 import APPROVED
        # Do not evaluate processed DC-corrected PCM as original silence.
        # An independently reapproved original r1 could be supported later.
        if type(uid) is str and uid in APPROVED:return "unsupported-recovery-mix",None
        return self._view.ready_plan(track,uid=uid)
    def loader(self):
        from primary_cues_012 import PrimaryCueLoader
        return PrimaryCueLoader(self)

def runtime_decision(track,uid,plan,anchor,matcher,pcm,features,now):
    """Adapter to actual anchored proof. Direct MPRIS is not acoustic proof.
    Position is the fresh anchor corrected by the existing verified offset,
    never used to generate a C frame. Conservative PCM peak threshold agrees
    with the canonical mask (-70.1 dBFS); no silence from missing samples.
    """
    if not isinstance(plan,SilencePlan) or plan.track!=track or plan.uid!=uid:return None
    if anchor is None or matcher is None or anchor.uid!=uid:return None
    if (matcher.identity!=anchor.identity or matcher.verified!=anchor.identity
            or matcher.epoch!=anchor.epoch or matcher.epoch_verified is not True
            or matcher.silence_proof is not True):return None
    expected=anchor.expected(now)
    if expected is None or not _number(matcher.offset):return None
    if not _number(matcher.last_at) or not 0<=now-matcher.last_at<=.24:return None
    if len(pcm)!=320 or any(type(x) is not int or abs(x)>10 for x in pcm):return None
    # Matcher already distinguishes capture-gap, pause, seek and quiet.
    diag=features.get("sync_lock",{})
    if diag.get("anchor_epoch")!=anchor.epoch or diag.get("reason")!="quiet":return None
    position=expected-matcher.offset
    e=PlaybackEvidence(uid,anchor.epoch,position,anchor.duration,"playing",True,
                       "quiet",uid,anchor.epoch,features.get("mapped") is True)
    d=classify(e,plan,protected=False)
    return d if d.state=="mapped-silence" else None
