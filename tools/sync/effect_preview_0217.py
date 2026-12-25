"""Read-only, latest-only shadow of 25 optional prepared C/6s candidates.

No Proxy, sender, timing probes, audio capture, model inference or persistence.
A musical cue, a previous ACK estimate and an approved colour pair are not
permission to stage a frame. In 0.2.24 no live cadence/permit is wired here.
"""
from dataclasses import dataclass
from math import isfinite
import json
import re
from threading import Condition, Thread
from time import monotonic

from effect_candidates_0216 import ALL_IDS, EffectCandidateView
from instrument_lab import ROOT, locate_primary
from neural_map import PREFIX
from qualitative_palette_0218 import snapshot as qualitative_palette_snapshot
from send_policy import protected
from spatial_dwell_025 import ink, ordinary
from verified_body_0216 import cancellation, ObsoletePlan

_UID=re.compile(r"[a-f0-9]{64}-[0-9]{1,12}\Z")
_PAIR=re.compile(r"[a-f0-9]{24}\Z")
MAX_FRAME_AGE=.8
PLAN_REFRESH=4.
ROOM=(47,111,200)

def finite(v):return type(v) in (int,float) and isfinite(v)
def mapping(v):return v if isinstance(v,dict) else {}
def valid_uid(v):return type(v) is str and _UID.fullmatch(v) is not None
def integer(v):return type(v) is int and v>=0

@dataclass(frozen=True,slots=True)
class Binding:
    track:str
    uid:str|None
    mode:str
    session:str|None
    epoch:int|None
    anchor_epoch:int|None
    anchor_generation:int|None
    ledger_generation:int|None
    requested:str
    brightness:int
    settings:str

@dataclass(frozen=True,slots=True)
class Cursor:
    binding:Binding
    position:float|None=None
    frame_id:int|None=None
    frame_generation:float|None=None
    def public(self,uid=None):
        b=self.binding
        return dict(track=b.track,uid=b.uid or uid,mode=b.mode,session=b.session,epoch=b.epoch,
                    anchor_epoch=b.anchor_epoch,anchor_generation=b.anchor_generation,ledger_generation=b.ledger_generation,
                    requested=b.requested,brightness=b.brightness,position_s=self.position,
                    frame_id=self.frame_id,frame_generation_s=self.frame_generation)

def cursor_for_state(state,now):
    """Manual selection may load a plan but NEVER implies playback position."""
    if not isinstance(state,dict) or not finite(now):return None,"waiting"
    f=mapping(state.get("features"));cfg=mapping(state.get("settings"))
    d=mapping(f.get("_diagnostic"));t=mapping(state.get("telemetry"))
    choices=mapping(state.get("choices")).get("pilot",())
    requested=cfg.get("pilot")
    def known(label):
        return type(label) is str and label.startswith(PREFIX) and label.isprintable() and 0<len(label)-len(PREFIX)<=512 and isinstance(choices,(list,tuple)) and label in choices
    if not isinstance(requested,str) or not integer(state.get("brightness")):return None,"waiting"
    try:setting_key=json.dumps(cfg,sort_keys=True,separators=(",",":"),allow_nan=False)
    except (TypeError,ValueError):return None,"waiting"
    mode=state.get("mode")
    if mode=="music":
        actual=d.get("track");uid=d.get("map_uid");anchor_uid=d.get("sync_anchor_uid")
        pos=f.get("position");stamp=d.get("generation_s");epoch=d.get("map_epoch")
        ae,ag=d.get("sync_anchor_epoch"),d.get("sync_generation")
        anchor_complete=integer(ae) and integer(ag) and valid_uid(anchor_uid)
        ledger=d.get("cue_ledger_epoch")
        ledger_ok=(isinstance(ledger,(tuple,list)) and len(ledger)==2 and isinstance(ledger[0],(tuple,list))
                   and tuple(ledger[0])==(actual,uid) and integer(ledger[1]))
        if (f.get("mapped") is not True or not known(actual) or not valid_uid(uid)
                or mapping(state.get("track_smoothness")).get("track")!=actual
                or known(requested) and requested!=actual
                or d.get("requested_pilot")!=requested
                or anchor_uid is not None and (not anchor_complete or anchor_uid!=uid)
                or not ledger_ok or not integer(epoch) and not anchor_complete
                or not finite(pos) or not 0<=pos<=5100 or not finite(d.get("position_s")) or abs(pos-d["position_s"])>.001
                or not finite(stamp) or not 0<=now-stamp<=MAX_FRAME_AGE or not integer(d.get("frame_id"))
                or d.get("generation_brightness")!=state["brightness"]
                or t.get("active") is not True or type(t.get("session")) is not str or not t["session"]
                or mapping(f.get("sync_lock")).get("state") in ("hold","end")):
            return None,"unconfirmed_cursor"
        return Cursor(Binding(actual,uid,mode,t["session"],epoch if integer(epoch) else None,
                              ae if anchor_complete else None,ag if anchor_complete else None,ledger[1],
                              requested,state["brightness"],setting_key),pos,d["frame_id"],stamp),"mapped"
    if mode=="idle" and known(requested):
        return Cursor(Binding(requested,None,mode,None,None,None,None,None,requested,state["brightness"],setting_key)),"manual"
    return None,"waiting"

def _current_pair(state,room,candidates,palette):
    if state.get("preview") is True:return "no_physical_proof",()
    if (room.get("approximate",True) or room.get("warning") or type(room.get("led_count")) is not int or room.get("led_count")!=200
            or room.get("boundaries")!=[47,111]):return "room_unconfirmed",()
    if palette.get("warning"):return "palette_invalid",()
    valid=[]
    if isinstance(candidates,(list,tuple)):
        for pair in candidates:
            if not isinstance(pair,dict):continue
            k=pair.get("id");codes=pair.get("codes")
            if (type(k) is not str or not _PAIR.fullmatch(k) or pair.get("route")!="diy_upload"
                    or pair.get("controller")!=state.get("device") or pair.get("led_count")!=200 or pair.get("boundaries")!=[47,111]
                    or not isinstance(codes,list) or len(codes)!=2 or any(type(c) is not str for c in codes)
                    or not ink(*codes)):continue
            valid.append(pair)
    if not valid:return "no_verified_pair",()
    approved=palette.get("approved_ids",())
    if not isinstance(approved,list):return "pair_not_approved",()
    matching=tuple({"id":v["id"],"codes":v["codes"][:]} for v in valid if v["id"] in approved)
    if not matching:return "pair_not_approved",()
    if palette.get("enabled") is not True:return "palette_disabled",()
    return "approved_pair_present",matching

def _blockers(state,cursor,current,palette_state):
    """Report precisely what is *not* proven, never synthesize a live Permit."""
    f=mapping(state.get("features"));t=mapping(state.get("telemetry"))
    transport=mapping(t.get("transport_ack"))
    blockers=["shadow_only","no_verified_timing","baseline_cadence_unproven"]
    if palette_state!="approved_pair_present":blockers.append(palette_state)
    if cursor and cursor.position is not None:
        if (not ordinary(f) or protected(f) or f.get("ai_downbeat") or f.get("_silence_veto_optional")):blockers.append("protected_c")
        elif not current: blockers.append("no_current_cue")
        else:
            nk,left=f.get("next_kick"),f.get("ai_left")
            remaining=min((nk/100 if finite(nk) else 0),(left if finite(left) else 0),current[0].end-cursor.position)
            if remaining<1.1:blockers.append("c_window_too_short")
    else:blockers.append("unconfirmed_cursor")
    # Historical current-session ACK estimates are displayed only as context;
    # a warm envelope does not provide run-specific/epoch-bound timing proof.
    observed=transport.get("phase")
    return blockers,{"status":"no_verified_timing","observed":observed if observed in ("cold","warm") else "unknown",
                      "basis":"descriptive ACK envelope only; not slot authorization"}

class EffectPreview:
    """One worker, one latest generation, no polling/load until diagnostic GET."""
    def __init__(self,root=ROOT,*,view=None,resolver=locate_primary,clock=monotonic):
        self.root=root;self.view=view if view is not None else EffectCandidateView(root)
        self.resolver=resolver;self.clock=clock
        self.cv=Condition();self.closed=False;self.pending=False;self.binding=None
        self.sequence=0;self.result=("waiting",None,None);self.loaded_at=-10000.
        self.worker=Thread(target=self._run,name="effect-shadow-0217",daemon=True);self.worker.start()
    def close(self):
        with self.cv:self.closed=True;self.sequence+=1;self.cv.notify_all()
        self.worker.join(.3)
    def _run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:self.closed or self.pending)
                if self.closed:return
                self.pending=False;key=self.binding;seq=self.sequence
            def obsolete():
                with self.cv:return self.closed or self.sequence!=seq or self.binding!=key
            if key is None:continue
            try:
                with cancellation(obsolete):
                    song=self.resolver(key.track.removeprefix(PREFIX),self.root)
                    uid=song.uid
                    if not valid_uid(uid) or key.uid is not None and key.uid!=uid:
                        result=("stale",None,None)
                    else:
                        status,plan=self.view.ready_plan(key.track,uid=uid)
                        if plan is not None and (plan.uid!=uid or plan.track!=key.track):
                            result=("stale",None,None)
                        else:result=(status,plan,uid)
            except ObsoletePlan:continue
            except FileNotFoundError:result=("missing",None,None)
            except Exception:result=("invalid",None,None)
            with self.cv:
                if not self.closed and self.sequence==seq and self.binding==key:
                    self.result=result;self.loaded_at=self.clock()
    def snapshot(self,state,*,room=None,candidates=(),palette=None):
        now=self.clock();cursor,status=cursor_for_state(state,now)
        key=cursor.binding if cursor else None
        with self.cv:
            if key!=self.binding:
                self.sequence+=1;self.binding=key
                self.result=("loading" if key else "waiting",None,None)
                self.loaded_at=now;self.pending=key is not None;self.cv.notify_all()
            elif key is not None and now-self.loaded_at>=PLAN_REFRESH and not self.pending and self.result[0]!="loading":
                self.sequence+=1;self.result=("loading",None,None)
                self.loaded_at=now;self.pending=True;self.cv.notify_all()
            seq=self.sequence;loaded,plan,uid=self.result
        palette_state,pairs=_current_pair(state,mapping(room),candidates,mapping(palette))
        current=()
        total=0;first=None
        if cursor and plan is not None and plan.track==key.track and plan.uid==uid and (key.uid is None or key.uid==uid):
            total=len(plan.events)
            if cursor.position is not None:
                current=plan.candidates_at(cursor.position,ALL_IDS)
            elif key.mode=="idle" and plan.events:
                first=plan.events[0].public()
        blockers,transport=_blockers(state,cursor,current,palette_state)
        # If another request switched tracks while assembling this response,
        # suppress the previous result even if the caller retained its snapshot.
        with self.cv:
            if self.sequence!=seq or self.binding!=key:
                return dict(schema=1,shadow=True,sent=False,active_count=0,generation=self.sequence,
                            status="stale_generation",binding=None,cue=None,example=None,count=0,
                            blockers=["shadow_only","unconfirmed_cursor"],palette={"status":"unknown","pairs":[]},
                            qualitative_palette={"status":"unknown","strong_proof":False},
                            transport={"status":"no_verified_timing"},cadence="baseline_cadence_unproven")
        return dict(schema=1,shadow=True,sent=False,active_count=0,generation=seq,
                    status=loaded if cursor else status,binding=cursor.public(uid) if cursor else None,
                    cue=current[0].public() if current else None,concurrent_count=len(current),example=first,count=total,
                    blockers=blockers,palette={"status":palette_state,"pairs":pairs},transport=transport,
                    qualitative_palette=qualitative_palette_snapshot(state,mapping(room)),
                    cadence="baseline_cadence_unproven")
