"""Fail-closed precompiled native cue executor. Opt-in; no plan or physical
short calibration -> no work, no light commands. No live audio/inference here.
The existing engine supplies actual C frames and verified MPRIS phase.
"""
import time
import math
from controller_probe import short_calibration_reserve
from native_music_plan_0212 import load,verify
from audition_cues_0210 import ROOT,FILE,VARIANT
from neural_map import PREFIX
from send_policy import mandatory
from spatial_dwell_025 import ordinary

SPECIAL=("native_gradient","ai_gap","ai_fade","ai_relight","ai_blackout","ai_cool_tail",
         "ai_sparse","ai_lattice","ai_pair","ai_omit","ai_trail","ai_fifth","ai_relax","ai_entry")
def compatible(code):
    if type(code) is not str or len(code)!=7 or code=="#000000":return False
    try:v=bytes.fromhex(code[1:])
    except ValueError:return False
    return len(v)==3 and 6<=sum(v)<=7 and 3<=max(v)<=5

def source_stamps(r):
    uid=r["uid"];root=ROOT
    paths=(root/(uid+".rgbz"),root.parent/"neural/maps"/(uid+".json.z"),
           root.parent/"neural/stems"/uid/"light.z",root.parent/"primary-analysis-v1"/VARIANT/(uid+".json.z"),
           root/"catalog.json",FILE,root/"styles.json",root.parent/"instrument-cues-v2"/(uid+".json.z"))
    result=[]
    for p in paths:
        try:
            st=p.stat();result.append((st.st_ino,st.st_size,st.st_mtime_ns))
        except FileNotFoundError:result.append(None)
    return tuple(result)

def preparation_status(diagnostics):
    count=diagnostics.get("reserve_rejected",0)
    if count and not diagnostics.get("admitted"):
        return (f"β: нет безопасного окна. Возврат требует резерв {diagnostics['required_ms']} мс; "
                f"в {count} проверенных окнах до следующей защищённой команды максимум "
                f"{diagnostics['max_rejected_gap_ms']} мс. Исходный свет сохранён.")
    return None

class NativeSession:
    def __init__(self,bridge,records,settings,clock=time.monotonic):
        self.bridge=bridge;self.records=records;self.settings=dict(settings);self.clock=clock
        self.used=set();self.last_end=-1e9

    @classmethod
    def prepare(cls,bridge,settings,brightness,room,smoothness,device,diagnostics=None):
        if bridge is None or brightness!=3 or settings.get("native_accent_beta") is not True or settings.get("sync_lock_v2") is not True or settings.get("scheduler_v2") is not True:
            return None
        plans={}
        diagnostics={} if diagnostics is None else diagnostics
        checked={}
        for name,record in load().items():
            if not record["cues"]:continue
            # Exact physical short calibration, not controller ACK alone.
            cues=[]
            for c in record["cues"]:
                rgb=c["expected_rgb"]
                if rgb not in checked:checked[rgb]=short_calibration_reserve(device,rgb)
                if checked[rgb] is not None:cues.append(c)
            if not cues:continue
            val=smoothness.value(PREFIX+name)
            if val!=0:continue
            try: r=verify(name,settings,brightness,room,val)
            except (OSError,ValueError,TypeError,KeyError):continue
            admitted=[]
            for c in cues:
                required=checked[c["expected_rgb"]]
                gap=c["next_protected_ms"]-c["dood_send_ms"]
                if gap<required:
                    diagnostics["reserve_rejected"]=diagnostics.get("reserve_rejected",0)+1
                    diagnostics["max_rejected_gap_ms"]=max(gap,diagnostics.get("max_rejected_gap_ms",0))
                    diagnostics["required_ms"]=max(required,diagnostics.get("required_ms",0))
                else:admitted.append(c)
            if admitted:
                diagnostics["admitted"]=diagnostics.get("admitted",0)+len(admitted)
                plans[PREFIX+name]=(dict(r,cues=admitted),source_stamps(r))
        return cls(bridge,plans,settings) if plans else None

    def pick(self,ctx,f,ack,position):
        r_stamp=self.records.get(ctx.get("track"))
        if not r_stamp or position is None or not ordinary(f) or self.clock()-self.last_end<2:
            return None
        r,stamp=r_stamp
        if ctx.get("sync_anchor_uid")!=r["uid"]:return None
        if (not isinstance(ack,dict) or ack.get("route")!="bulk" or ack.get("map_epoch")!=ctx.get("map_epoch")
                or ack.get("track")!=ctx.get("track") or not isinstance(ack.get("ack_s"),(int,float))
                or not 0<=self.clock()-ack["ack_s"]<=.70):return None
        raw=ctx.get("position_s")
        if not isinstance(raw,(int,float)):return None
        for cue in r["cues"]:
            if cue["cue_id"] in self.used:continue
            if abs(raw*1000-cue["entry_position_ms"])<=40 and abs(position*1000-cue["entry_send_ms"])<=30 and ack.get("rle")==cue["prior_rle"]:
                # A late start cannot shorten the calibrated floor.
                if cue["dood_send_ms"]-position*1000>=675 and source_stamps(r)==stamp:return cue
        return None

    def execute(self,cue,entry_ctx,read,original_fill,stop,*,event=lambda *a,**k:None):
        """Controller action only with an exact live binding and all host
        commits. Read returns (current player position, recent raw frames)
        or None on ANY epoch/settings/brightness/source change.
        """
        self.used.add(cue["cue_id"])
        initial=read()
        if initial is None:return dict(outcome="not_started")
        position=initial[0];delta=round(cue["dood_send_ms"]-position*1000)
        if not 675<=delta<=2000:return dict(outcome="not_started")
        ident=time.monotonic_ns()
        target=None;seen=entry_ctx.get("frame_id",0)
        started=False;aborting=False
        def abort():
            nonlocal aborting
            aborting=True
            try:r=self.bridge._request("music_accent_abort_wait",5,{"id":ident})
            except Exception:raise RuntimeError("Native акцент: состояние выхода неизвестно; синхронизация остановлена.")
            if type(r) is not dict or r.get("outcome")!="cancelled_static" or r.get("rgb")!="#010201":
                raise RuntimeError("Native акцент: отмена не подтверждена.")
            return dict(outcome="cancelled",receipt=r)
        def observe():
            nonlocal target,seen
            state=read()
            if stop.is_set() or state is None:return None
            pos,records=state
            for rec in records:
                start,raw,f,ctx=rec
                i=ctx.get("frame_id",0)
                if i<=seen:continue
                seen=i
                if (ctx.get("map_epoch")!=entry_ctx.get("map_epoch") or ctx.get("sync_generation")!=entry_ctx.get("sync_generation")
                        or ctx.get("track")!=entry_ctx.get("track") or not f.get("mapped")):return None
                rawpos=ctx.get("position_s")
                if not isinstance(rawpos,(int,float)):return None
                special=any(k in f for k in SPECIAL) or bool(f.get("primary_reaction_candidate") or f.get("arrangement_candidate") or f.get("weak_mix_texture"))
                if special:return None
                color,zones=original_fill(raw,f)
                if mandatory(f):
                    matches=(abs(rawpos*1000-cue["accent_position_ms"])<=40
                             and abs(rawpos*1000+f.get("advance",0)-cue["accent_phase_ms"])<=50
                             and color==cue["expected_rgb"] and f.get("ai_section")==cue["section"]
                             and (f.get("ai_strong") or f.get("ai_cut",0)>=.5 or f.get("ai_downbeat")))
                    if not matches:return None
                    target=(start,raw,f,ctx,zones)
                elif color is None or not compatible(color):
                    # Permit selected accent raw hold/recovery ONLY after
                    # exact target generation; no unnoticed new dark frame.
                    if target is None:return None
            return pos
        def wait_until(ms,need_target=False):
            limit=self.clock()+2.1
            while self.clock()<limit:
                pos=observe()
                if pos is None:return False
                diff=ms-pos*1000
                if diff<=12 and (not need_target or target is not None):return diff>=-18
                if diff< -18:return False
                if stop.wait(.006):return False
            return False
        try:
            started=True
            ready=self.bridge._request("music_accent_begin",3,
                {"id":ident,"before":cue["prior_segments"],"dark":cue["dark"],"target_ms":delta})
            if type(ready) is not dict or ready.get("id")!=ident or ready.get("native_ack") is not True:
                raise RuntimeError("Native акцент: вход не подтверждён.")
            event("native_music_entry",entry_ctx,cue_id=cue["cue_id"],note="ACK native; geometry not optical")
            pos=observe()
            if pos is None or type(ready.get("remaining_ms")) is not int or abs(ready["remaining_ms"]-(cue["dood_send_ms"]-pos*1000))>40:
                return abort()
            if not wait_until(cue["den_send_ms"]):return abort()
            den=self.bridge._request("music_accent_den",1,{"id":ident})
            if den!="den_written":return abort()
            if not wait_until(cue["dood_send_ms"],True):return abort()
            # Fresh phase/source checked again after DEN. No dark return if
            # actual target frame did not match original intended payload.
            if observe() is None or target is None:return abort()
            pos=read()
            if pos is None or abs(pos[0]*1000-cue["dood_send_ms"])>18:return abort()
            result=self.bridge._request("music_accent_fire",3,{"id":ident})
            if type(result) is not dict or result.get("id")!=ident or result.get("outcome")!="dark_ack" or result.get("rgb")!=cue["expected_rgb"]:
                raise RuntimeError("Native акцент: тёмный кадр не подтверждён.")
            marks=result.get("marks")
            if type(marks) is not list or len(marks)>32:raise RuntimeError("Native акцент: отсутствуют подтверждённые отметки.")
            steps={m.get("step"):m.get("ms") for m in marks if type(m) is dict}
            a,b=steps.get("fill_request_start"),steps.get("fill_ack")
            if not (type(a) in (int,float) and type(b) in (int,float) and math.isfinite(a) and math.isfinite(b) and 0<=a<=b):
                raise RuntimeError("Native акцент: отсутствует подтверждение DOOD.")
            return dict(outcome="success",receipt=result,target=target,ack_host=self.clock())
        except (OSError,RuntimeError,ValueError,TypeError,KeyError):
            if aborting:raise
            if started:
                # Could have been received; never blindly resend original
                # fill until a bounded cancellation reports known static.
                return abort()
            return dict(outcome="not_started")
        finally:self.last_end=self.clock()
