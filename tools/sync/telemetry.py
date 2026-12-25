"""Passive diagnostics for the 0.1.4 C music sender. Never emits device commands.

Light classes describe requested RGB after a successful application/proxy reply, not
optical measurements. Bulk has no separate brightness byte; native pixels are unknown.
"""
from profile_paths import DATA_HOME
from collections import Counter, deque
from itertools import groupby
from pathlib import Path
import json
import math
import os
import queue
import threading
import time
import uuid

PROFILE=DATA_HOME/'diagnostics'
CLASSES=("unknown","native","mono","black+one","multi-lit","black")
LIMIT=16*1024*1024 # three rotating chunks (48 MiB max); keep an entire normal song
CUES=("mapped","direct_fill","impact","drum","onset","hit","lit","whole","hold",
      "reserve_bass","kick_age","next_kick","advance","ai_section","ai_age","ai_left",
      "ai_effect","ai_strong","ai_drum","ai_fade","ai_relight","ai_gap","ai_blackout",
      "ai_cut","ai_crest","ai_fill","ai_entry","ai_snare","ai_pair","ai_omit","ai_fifth",
      "native_gradient","gradient_variant","layer_entry","composition_kind","composition_phase")


def _number(v):
    return type(v) in (int,float) and math.isfinite(v)


def _instrument_value(v,depth=0,budget=None):
    # Whitelist only the three declared, non-audio semantic fields. Cap nested
    # cue sizes even if a future instrument provider sends malformed metadata.
    if budget is None:budget=[96]
    if budget[0]<=0 or depth>3:return None
    budget[0]-=1
    if type(v) is str:return v[:96]
    if v is None or type(v) is bool or _number(v):return v
    if type(v) in (list,tuple):
        return [_instrument_value(x,depth+1,budget) for x in v[:20] if budget[0]>0]
    if type(v) is dict:
        out={}
        for k,x in v.items():
            if len(out)>=20 or budget[0]<=0:break
            if type(k) is str:out[k[:64]]=_instrument_value(x,depth+1,budget)
        return out
    return None


def _context(track, pos, fid):
    return dict(frame_id=fid,track=str(track or "")[:512],position_s=pos if _number(pos) else None)


def describe(pixels,brightness,route=None,native=None):
    """Lossless RLE of the exact command's input; no resampling or pixel preview."""
    common=dict(brightness=brightness,route=route,wire_brightness=brightness if route in ("fill","native","color") else None)
    if native is not None or route=="native":
        return common|{"native":dict(native or {}),"rle":None,"runs":None,"lit_colors":None,"class":"native"}
    if type(pixels) not in (tuple,list) or len(pixels)!=200:
        return common|{"rle":None,"runs":None,"lit_colors":None,"class":"unknown"}
    rle=[[sum(1 for _ in g),c] for c,g in groupby(pixels)]
    colors={c for _,c in rle}; lit=colors-{"#000000"}
    cls="black" if not lit else "multi-lit" if len(lit)>=2 else "mono" if len(colors)==1 else "black+one"
    return common|{"rle":rle,"runs":len(rle),"lit_colors":len(lit),"class":cls}


def slot_reason(f, gates, bulk, fill, allowed, recovery_allowed, age, target_distinct):
    """Witnesses only. Named pass/fail booleans in 'gates' are the actual scheduler calls."""
    if not allowed:return "decorative_backoff"
    if any(f.get(k) for k in ("drum","lit","impact","whole","reserve_bass","hold")):return "original_hit_priority"
    if any(k in f for k in ("ai_fade","ai_relight","native_gradient","ai_blackout","ai_cool_tail")):return "original_special"
    if not target_distinct:
        if f.get("instrument_layers"):
            from original_composition import _instrument_protected
            return "instrument_protected" if _instrument_protected(f) else "no_distinct_calibrated_color"
        return "identical_target"
    if any(gates.values()):return "no_distinct_compact_color"
    if age>.20:return "aged_frame"
    if not recovery_allowed:return "recovery_backoff"
    if bulk is None or fill is None:return "missing_recovery_measurement"
    return "no_eligible_slot"


class _Journal:
    """Nonblocking producer; only this background worker touches the disk."""
    def __init__(self,path):
        self.path=Path(path);self.q=queue.Queue(maxsize=256);self.closed=threading.Event()
        self.dropped=0;self.error=False;self.worker=threading.Thread(target=self._run,daemon=True)
        self.worker.start()

    def put(self,row):
        if self.error or self.closed.is_set():self.dropped+=1;return
        try:self.q.put_nowait(row)
        except queue.Full:self.dropped+=1

    def _run(self):
        fd=None
        try:
            p=self.path;p.mkdir(mode=0o700,parents=True,exist_ok=True)
            if p.is_symlink() or p.stat().st_uid!=os.getuid():raise OSError("unsafe journal directory")
            f=p/"music.jsonl"
            while not self.closed.is_set() or not self.q.empty():
                try:row=self.q.get(timeout=.1)
                except queue.Empty:continue
                raw=(json.dumps(row,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n").encode()
                if fd is None or os.fstat(fd).st_size+len(raw)>LIMIT:
                    if fd is not None:os.close(fd);fd=None
                    if f.exists() and f.stat().st_size+len(raw)>LIMIT:
                        old=p/"music.1.jsonl"
                        if old.exists():os.replace(old,p/"music.2.jsonl")
                        os.replace(f,old)
                    fd=os.open(f,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
                remaining=memoryview(raw)
                while remaining:
                    n=os.write(fd,remaining)
                    if n<=0:raise OSError("short journal write")
                    remaining=remaining[n:]
        except Exception:self.error=True
        finally:
            if fd is not None:os.close(fd)

    def close(self):
        self.closed.set()
        self.worker.join(timeout=.5)


from primary_trace_013 import PrimaryTrace,GATES
from ack_evidence_026 import AckEvidence, Spans
from ack_classes_0218 import AckClasses
from pipeline_proof_0220 import PipelineProof

class Telemetry:
    def __init__(self,*,path=None,clock=time.monotonic):
        self.clock=clock;self.path=path;self.lock=threading.RLock();self.journal=None
        self.log_dropped=0;self.log_error=False;self.active=False;self.session=None
        self.passive_timing=None
        self.last_passive=None
        self.historical_ack_timing=None
        self.last_historical_ack_timing=None
        self._reset()

    def _reset(self):
        self.dwell={k:0. for k in CLASSES};self.current_class="unknown";self.since=self.clock()
        self.counts=Counter();self.skipped=Counter();self.recent=deque(maxlen=64)
        self.last_ack=self.last_intent=None;self.fid=0;self.last_hit=None
        self._last_selection=None
        self.primary_trace=PrimaryTrace()
        self.ack_evidence=AckEvidence()
        self.ack_spans=Spans()
        self.ack_classes=AckClasses()
        self.pipeline_proof=PipelineProof()

    def start(self):
        with self.lock:
            if self.active:return
            self._reset();self.log_dropped=0;self.log_error=False
            self.last_historical_ack_timing=None
            self.session=uuid.uuid4().hex[:16];self.active=True
            if self.path is not None:
                try:self.journal=_Journal(self.path)
                except (OSError,RuntimeError):self.log_error=True
            self.event("session_start")

    def event(self,kind,ctx=None,**fields):
        with self.lock:
            if not self.active:return
            probe=self.primary_trace;context=ctx or {};why=fields.get("reason")
            notes=[]
            self.pipeline_proof.event(kind,context,fields)
            if kind in ("map_changed","stale_ack") or kind=="skip" and why=="unmapped":
                self.ack_spans.update(self.clock())
                self.ack_classes.break_chain()
                if self.passive_timing is not None:self.passive_timing.clear()
                if self.historical_ack_timing is not None:self.historical_ack_timing.clear()
            if kind=="primary_session":probe.config(fields)
            elif kind=="_primary_gate":
                if why in GATES:notes=probe.reason(context,why,self.clock)
                for tag,data in notes:self.event(tag,data)
                return
            elif kind=="skip" and why=="unmapped":notes=probe.unmapped(context,self.clock)
            elif kind=="primary_reaction_ack":probe.reason(context,"ack",self.clock)
            elif kind in ("skip","slot_rejected","scheduler_veto","stale_ack") and probe.enabled:
                if type(why) is str and len(why)<=48 and why.isascii() and why.replace("_","").isalnum():
                    notes=probe.reason(context,kind+":"+why,self.clock)
            for tag,data in notes:self.event(tag,data)
            row=dict(ctx or {});row.update(fields)
            row.update(event=kind,session=self.session,schema=1)
            if "mono_s" not in row:row["mono_s"]=self.clock()
            self.counts[kind]+=1
            if kind in ("slot_evaluated","slot_rejected","skip"):
                for gate,ok in row.get("gates",{}).items():
                    self.counts["gate_"+gate+("_pass" if ok else "_reject")]+=1
            if kind in ("skip","slot_rejected"):self.skipped[row.get("reason",kind)]+=1
            if self.journal:self.journal.put(row)
            if kind not in ("generated","queued","intent","slot_evaluated"):
                self.recent.append({k:v for k,v in row.items() if k not in ("rle","source_rle","raw_rgb","native","gates","cues")})

    def frame(self,track,position,features,*,raw_rgb=None,brightness=None,context=None):
        with self.lock:
            self.fid+=1
            ctx=_context(track,position,self.fid)
            cues={k:features[k] for k in CUES if k in features and
                  (type(features[k]) in (bool,str) or _number(features[k]))}
            for key in ("instrument_layers","instrument_entrances","instrument_spectrum"):
                if key in features:cues[key]=_instrument_value(features[key])
            hit=cues.get("hit")
            if type(hit)==int:
                prev=self.last_hit
                if (prev is not None and hit>prev) or (prev is None and hit>0):
                    self.counts["rhythm_accepted"]+=hit-prev if prev is not None and prev<=hit else 1
                    cues["accepted"]=True
                self.last_hit=hit
            ctx["cues"]=cues
            if self.historical_ack_timing is not None:
                try:
                    from historical_ack_0220 import ordinary_source
                    ctx["natural_ordinary_source"]=ordinary_source(features) and not cues.get("accepted",False)
                except Exception:
                    # Diagnostic-only: never interrupt original frame generation.
                    ctx["natural_ordinary_source"]=False
            if context is not None:
                context.update(ctx)
                if _number(context.get("generation_s")):ctx["generation_s"]=context["generation_s"]
            for tag,fields in self.primary_trace.observe(ctx|{"map_epoch":(context or {}).get("map_epoch")},features,self.clock):
                self.event(tag,fields)
            self.event("generated",ctx,raw_rgb=raw_rgb,brightness=brightness)
            return self.fid

    def intent(self,ctx,pixels,brightness,pattern=None,*,source=None):
        with self.lock:
            rec=dict(ctx or {})|describe(pixels,brightness,"intent")|dict(pattern=pattern)
            if source is not None:
                rec["source_rle"]=rec["rle"] if source is pixels else describe(source,brightness)["rle"]
            self.last_intent=rec
            self.event("intent",rec)

    def sent(self,ctx,route,pixels,brightness,*,native=None,descriptor=None):
        with self.lock:
            rec=descriptor if descriptor is not None else describe(pixels,brightness,route,native)
            t=self.clock();self.event("sent",ctx,**rec,mono_s=t,sent_s=t)
            return t

    def _transition(self,cls,at):
        self.dwell[self.current_class]+=max(0.,at-self.since)
        self.since=max(at,self.since);self.current_class=cls

    def ack(self,ctx,route,pixels,brightness,sent,*,native=None,at=None,descriptor=None,transport_ok=True,receipt=None):
        at=self.clock() if at is None else at
        with self.lock:
            if not self.active:return
            info=descriptor if descriptor is not None else describe(pixels,brightness,route,native)
            rec=dict(ctx or {})|info|dict(sent_s=sent,ack_s=at,elapsed_ms=round(1000*max(0.,at-sent),3),mono_s=at)
            if self.passive_timing is not None:
                self.passive_timing.observe(rec,route,info["runs"],brightness,sent,at,time.time(),self.session,receipt,confirmed=transport_ok)
            if self.historical_ack_timing is not None:
                try:self.historical_ack_timing.observe(rec,route,info["runs"],brightness,sent,at,time.time(),self.session,receipt,confirmed=transport_ok)
                except Exception:
                    # Optional evidence must never interrupt C playback.
                    self.historical_ack_timing.error=True
            self.ack_classes.observe(rec,route,info["runs"],brightness,sent,at,self.session,receipt,confirmed=transport_ok)
            self.pipeline_proof.acknowledge(rec,route,info["runs"],brightness,sent,at,self.session,receipt,transport_ok)
            sample=self.ack_evidence.observe(route,info["runs"],sent,at,rec.get("map_epoch"),confirmed=transport_ok)
            if sample is not None:
                rec["transport_sample"]=sample
                self.ack_spans.update(at,rec["class"],rec["rle"],rec.get("map_epoch"))
            else:
                self.ack_spans.update(at)
            self.last_ack=rec;self._transition(rec["class"],at);self.event("ack",rec)

    def failed(self,ctx,route,sent,*,detail=None):
        at=self.clock()
        with self.lock:
            self._transition("unknown",at)
            self.ack_evidence.invalidate(at);self.ack_spans.update(at)
            self.ack_classes.failure()
            if self.historical_ack_timing is not None:self.historical_ack_timing.failure()
            if self.passive_timing is not None:self.passive_timing.clear()
            self.event("failed",ctx,route=route,sent_s=sent,mono_s=at,elapsed_ms=round(1000*max(0.,at-sent),3),detail=detail)

    def stop(self):
        with self.lock:
            if not self.active:return
            now=self.clock();self._transition(self.current_class,now);self.ack_spans.update(now)
            self.event("primary_summary",windows_with_observed_reason=dict(self.primary_trace.summary),
                       notes_throttled=self.primary_trace.muted)
            self.event("session_stop",mono_s=now,dwell_s=dict(self.dwell),counts=dict(self.counts),
                       transport_ack=self.ack_evidence.snapshot(now),ack_spans=self.ack_spans.snapshot(now),
                       log_dropped=self.journal.dropped if self.journal else 0)
            self.active=False;j=self.journal;self.journal=None
            passive=self.passive_timing;self.passive_timing=None
            historical=self.historical_ack_timing;self.historical_ack_timing=None
        if passive is not None:
            passive.close()
            with self.lock:self.last_passive=passive.snapshot()
        if historical is not None:
            try:
                historical.close();summary=historical.snapshot()
            except Exception:summary=dict(recording=False,error=True,authority=False,reason="history_close_failed")
            with self.lock:self.last_historical_ack_timing=summary
        if j:
            j.close()
            with self.lock:self.log_dropped=j.dropped;self.log_error|=j.error

    def snapshot(self):
        with self.lock:
            now=self.clock();dwell=dict(self.dwell)
            if self.active:dwell[self.current_class]+=max(0.,now-self.since)
            history=self.last_historical_ack_timing
            if self.historical_ack_timing is not None:
                try:history=self.historical_ack_timing.snapshot()
                except Exception:history=dict(recording=False,error=True,authority=False,reason="history_snapshot_unavailable")
            elif type(history) is dict and _number(history.get("expires_at")) and time.time()>history["expires_at"]:
                history=history|dict(n=0,exact=[],estimates=[],checked_at=None,expires_at=None)
            return dict(schema=1,active=self.active,session=self.session,current_class=self.current_class,
                        dwell_s={k:round(t,4) for k,t in dwell.items()},counts=dict(self.counts),
                        skipped=dict(self.skipped),last_decisions=list(self.recent),
                        primary_6s=dict(requested=self.primary_trace.requested,effective=self.primary_trace.enabled,
                             last_state=self.primary_trace.status[-1] if self.primary_trace.status else None,
                             windows_with_observed_reason=dict(self.primary_trace.summary),
                             notes_throttled=self.primary_trace.muted),
                        last_intent=self.last_intent,last_ack=self.last_ack,basis="proxy acknowledgement, not optical output",
                        transport_ack=self.ack_evidence.snapshot(now),ack_spans=self.ack_spans.snapshot(now),
                        transport_ack_classes=self.ack_classes.snapshot(now),
                        pipeline_proof=self.pipeline_proof.snapshot(self.ack_evidence.envelope(now).get("phase")),
                        historical_ack_timing=history,
                        passive_timing=self.passive_timing.snapshot() if self.passive_timing is not None else self.last_passive,
                        log_dropped=self.journal.dropped if self.journal else self.log_dropped,
                        log_error=self.journal.error if self.journal else self.log_error)


class ObservedProxy:
    """Wrap already decided calls; no extra requests, retries, or hardware actions."""
    def __init__(self,proxy,meter,ctx,brightness,variant=None):
        self.proxy=proxy;self.meter=meter;self.ctx=ctx;self.brightness=brightness;self.variant=variant

    def api(self,endpoint,**args):
        route={"diy_fill":"fill","diy_upload":"bulk","scene_effect":"native","color":"color"}.get(endpoint)
        if route is None:return self.proxy.api(endpoint,**args)
        native=None;p=None
        if route=="bulk":p=args["pixels"]
        elif route=="fill":p=("#"+args["rgb"],)*args["leds"]
        elif route=="color":p=("#"+args["rgb"],)*200
        else:native=dict(args,variant=self.variant)
        meter=self.meter
        info=describe(p,self.brightness,route,native)
        sent=meter.sent(self.ctx,route,p,self.brightness,native=native,descriptor=info)
        try:result=self.proxy.api(endpoint,**args)
        except Exception as exc:
            meter.failed(self.ctx,route,sent,detail=type(exc).__name__)
            self._close_previous_hold(sent)
            raise
        at=meter.clock()
        contract=getattr(type(self.proxy),"confirmed_transport_result",None)
        # Production's adapter is the authority for its decoded success
        # shape. Small in-process mock radios may return True explicitly,
        # but None from an unknown adapter is not proof of any ACK.
        transport_ok=(contract(self.proxy,endpoint,result) if callable(contract) else
                      result is True or type(result) is str and bool(result))
        receipt_method=getattr(type(self.proxy),"transport_receipt",None)
        receipt=receipt_method(self.proxy) if callable(receipt_method) else None
        meter.ack(self.ctx,route,p,self.brightness,sent,native=native,at=at,descriptor=info,transport_ok=transport_ok,receipt=receipt)
        self._close_previous_hold(sent)
        return result

    def _close_previous_hold(self,sent):
        # Record prior adaptation duration after the actual call, not before
        # send. This does not delay dispatch, add commands, or prove optics.
        tracker=getattr(self.meter,"same_wire_tracker",None)
        if tracker is not None:
            try:tracker.observe_next_send(sent)
            except Exception:pass
