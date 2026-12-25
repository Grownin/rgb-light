"""Bounded read-only C-map A/B lab. Only the private worker imports/patches the music engine."""
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from itertools import groupby
from pathlib import Path
import json, math, os, secrets, subprocess, sys, threading

from catalog_effects import MODES
from music_visuals import DEFAULTS,LIMIT,settings as checked
from neural_catalog import UID
from neural_map import PREFIX
from pilot_forms import ROOT
from weak_percussion import confirmed_room

HERE=Path(__file__).resolve(); MAX_S=1200; MAX_OUTPUT=48*1024*1024; MAX_JOB_S=230
OPTIONS=tuple(MODES)+("room","weak","current","room-off","weak-off","catalog-off","pitch-on","pitch-off","primary-on","primary-off","arrangement-on","arrangement-off","spatial-on","spatial-off","strict-c-on","strict-c-off")
SIZES={"b":16*1024**2,"c":16*1024**2,"stem":16*1024**2,"artist":2*1024**2,"style":2*1024**2,"pitch":2*1024**2,"primary_6s":48*1024**2}
def encoded(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def fingerprint(x):return sha256(encoded(x)).hexdigest()
def exactint(n,lo,hi):return type(n) is int and lo<=n<=hi
def stamp(p,maximum,required=True):
    if p.is_symlink() or not p.is_file():
        if not required and not p.exists():return None
        raise ValueError("Не найден допустимый файл карты.")
    if not 0<=p.stat().st_size<=maximum:raise ValueError("Размер карты превышает лимит.")
    return sha256(p.read_bytes()).hexdigest()

def request(body,state):
    if type(body) is not dict or set(body)!={"op","track","a","b","radio","comparison"}:raise ValueError("Неверные поля сравнения.")
    track=body["track"]
    if (type(track) is not str or not track.startswith(PREFIX) or not track.isprintable() or len(track)>540
        or track not in state.get("choices",{}).get("pilot",())):raise ValueError("Нужна точная доступная карта C.")
    if any(type(body[k]) is not str or body[k] not in OPTIONS for k in ('a','b')):raise ValueError("Неизвестный эффект.")
    if body['radio'] not in ('nominal','conservative','fault') or body['comparison'] not in ('fixed','sender'):raise ValueError("Неизвестная модель A/B.")
    cfg=checked({k:v for k,v in (state.get('settings') or {}).items() if k in DEFAULTS and k!='pilot'})
    cfg.pop('pilot',None)
    bri=state.get('brightness');smooth=state.get('ab_smoothness',0)
    if not exactint(bri,1,LIMIT) or not exactint(smooth,0,100):raise ValueError("Неверная яркость или плавность.")
    room=state.get("ab_room");bounds=confirmed_room(room)
    clean_room={"boundaries":list(bounds),"led_count":200,"approximate":False} if bounds else None
    return {k:body[k] for k in ('track','a','b','radio','comparison')}|dict(settings=cfg,brightness=bri,smoothness=smooth,room=clean_room)

def _values(lane,index):
    return lane["pool"][index] if index is not None else None
def _payload(lane,r,key="z"):
    return (r["route"],_values(lane,r[key]),r.get("wire_brightness"),r.get("native"))
def _signature(lane,events):
    groups={}
    for r in events:
        seq=groups.setdefault(r["p"],[]);seq.append(_payload(lane,r))
    return {(p,i):v for p,items in groups.items() for i,v in enumerate(items)}
def _intensity(z):
    return [(sum(bytes.fromhex(c[1:])),max(bytes.fromhex(c[1:])),c=="#000000") for n,c in z for _ in range(n)]
def lane_summary(lane,start,end):
    ac=lane['acks'];d=Counter();anchor=start;cls='unknown'
    state_changes=sorted([(r["ack"],r["cl"]) for r in ac]+[(r["failed_ms"],"unknown") for r in lane.get("failures",())])
    for t,new in state_changes:
        if t>end:break
        if t>=start:d[cls]+=max(0,t-anchor);anchor=t
        cls=new
    d[cls]+=max(0,end-anchor)
    window=[r for r in ac if start<=r['send']<end];sl=[r["slack"] for r in window if r.get("slack") is not None]
    severe=0;increased=0
    for r in window:
        if r["base"]==r["z"]:continue
        z=_values(lane,r["z"]);base=_values(lane,r["base"])
        if base is not None and z is not None:
            if _intensity(base)!=_intensity(z):severe+=1
            if (len(z)+13)//14>(len(base)+13)//14:increased+=1
    failed=[r for r in lane.get("failures",()) if start<=r["send"]<end]
    return dict(failed=len(failed),denied=dict(Counter(reason for tm,i,reason in lane["denied"] if start<=tm<end)),
                dwell_ms=dict(d),commands=len(window)+len(failed),routes=dict(Counter(r['route'] for r in window+failed)),
                bulk_packet_bins=dict(Counter(str((len(_values(lane,r["z"]))+13)//14) for r in window if r['route']=="bulk")),
                effects=dict(Counter(r['effect'] for r in window if r.get("effect"))),
                writer_ms=sum(max(0,min(end,r['ack'])-max(start,r['send'])) for r in ac)+sum(max(0,min(end,r['failed_ms'])-max(start,r['send'])) for r in lane.get('failures',())),
                slack_min_ms=min(sl,default=None),past_boundary=sum(v<0 for v in sl),
                mask_intensity_violations=severe,extra_packet_class=increased)

def comparison(a,b,start,end):
    group=[]
    for lane in (a,b):group.append(_signature(lane,[r for r in lane["acks"] if r['prot'] and start<=r['p']<end]))
    x,y=group;shared=x.keys()&y.keys()
    unchanged=sum(x[k]==y[k] for k in shared)
    expected=[set(t for t in l['expected'] if start<=t<end) for l in (a,b)]
    return dict(protected_a=len(x),protected_b=len(y),matched=len(shared),equal=unchanged,
                a_only=len(x.keys()-y.keys()),b_only=len(y.keys()-x.keys()),data=bool(x or y),
                source_a=len(expected[0]),source_b=len(expected[1]),source_a_only=len(expected[0]-expected[1]),
                source_b_only=len(expected[1]-expected[0]),no_wire_for_source_a=len(expected[0]-{k[0] for k in x}),
                no_wire_for_source_b=len(expected[1]-{k[0] for k in y}),different_shared=len(shared)-unchanged)

def worker(req,*,max_hops=None):
    from ab_sim import simulate,effective,NOMINAL,SEED
    from pilot_sync import Pilot
    from artist_colors import FILE
    from optical_calibration import PROFILE as optical_path,MAX_FILE as optical_limit
    catp=ROOT/"catalog.json"
    if catp.is_symlink() or not catp.is_file() or catp.stat().st_size>6*1024**2:raise ValueError("Недоступен каталог C.")
    entry=json.loads(catp.read_text())[req["track"].removeprefix(PREFIX)];uid=entry.get("id")
    if not isinstance(uid,str) or not UID.fullmatch(uid):raise ValueError("Некорректный ID карты.")
    paths={"b":ROOT/(uid+".rgbz"),"c":ROOT.parent/"neural"/"maps"/(uid+".json.z"),"stem":ROOT.parent/"neural"/"stems"/uid/"light.z","artist":FILE,"style":ROOT/"styles.json","pitch":ROOT.parent/"instrument-cues-v2"/(uid+".json.z")}
    a_cfg=effective(req["settings"],req["a"]);b_cfg=effective(req["settings"],req["b"])
    if any(cfg.get(k) for cfg in (a_cfg,b_cfg) for k in ("primary_reaction","bass_wave","quiet_fade","calm_smooth","arrangement_6s")):
        from primary_cues_012 import VARIANT
        paths["primary_6s"]=ROOT.parent/"primary-analysis-v1"/VARIANT/(uid+".json.z")
    def stamps():return {k:stamp(p,SIZES[k],k in ("b","c")) for k,p in paths.items()}
    source=stamps()
    manifest=dict(schema=1,engine="C sender / cooperative virtual clock v1",seed=SEED,uid=uid,
        source_fixture="synthetic silence, 8000 Hz × 320 samples; not original audio",maps=source,
        catalog_entry=fingerprint(entry),source_code={k:stamp(HERE.with_name(k),2*1024**2) for k in
         ("engine.py","ab_sim.py","ab_lab.py","music_engine.py","music_rhythm.py","music_visuals.py","pilot_sync.py","pilot_kicks.py","pilot_arrangement.py","pilot_layers.py","pilot_passages.py","neural_map.py","neural_dynamics.py","neural_reactions.py","catalog_effects.py","room_composition.py","weak_percussion.py","send_policy.py","original_composition.py","track_transitions.py","instrument_plan.py","instrument_accents.py","instrument_cues_v2.py","primary_cues_012.py","primary_analysis.py","primary_analysis_cli.py","primary_trace_013.py","telemetry.py","envelope_wave_012.py","arrangement_013.py","spatial_dwell_025.py","ack_evidence_026.py","early_spatial_026.py")},
        config=req,timebase={"hop_ms":40,"map_ms":10,"stem_ms":20,"virtual_tick_us":1},
        radio_us=NOMINAL,status_us=25000 if req["radio"]=="conservative" else 1000,
        radio_source="published nominal fixture; unmeasured bins use next benchmark class; native 150 ms assumed; conservative 1.25x + deterministic delay",
        fault="only for fault profile: first transaction after virtual 8s fails after 300ms; unknown thereafter",
        optical_revision=stamp(optical_path,optical_limit,False),
        optical="not modeled; screen gain only; no live colour eligibility inferred")
    manifest["effective"]={"a":a_cfg,"b":b_cfg}
    manifest["diff"]={k:[a_cfg[k],b_cfg[k]] for k in a_cfg if a_cfg[k]!=b_cfg[k]}
    lanes=[]
    for variant in ('a','b'):
        p=Pilot();p.select(req['track'])
        if not p.tracker or not p.neural or p.data.get('id')!=uid or p.neural.m.get('id')!=uid:raise ValueError("Карта C не подтверждена.")
        duration=int(round(p.data["duration_samples"]*1000/p.data["rate"]))
        if not 0<duration<=MAX_S*1000:raise ValueError("Лаборатория поддерживает до 20 минут на трек.")
        # Match original centisecond map extent; no fictional last partial hop.
        total=(len(p.tracker.reference)+3)//4
        if max_hops is not None:total=min(total,max_hops);duration=min(duration,total*40)
        lanes.append(simulate(req,p,total,req[variant]))
    if source!=stamps() or fingerprint(json.loads(catp.read_text())[req["track"].removeprefix(PREFIX)])!=manifest["catalog_entry"]:
        raise ValueError("Файлы карты изменились во время сравнения.")
    a,b=lanes
    def opportunity_digest(l):
        h=sha256()
        for r in l["acks"]:h.update(encoded([r["p"],r["t"],r["send"],r["ack"],_payload(l,r,"base")]))
        return h.hexdigest()
    match=opportunity_digest(a)==opportunity_digest(b)
    proof=comparison(a,b,0,duration);summaries=[lane_summary(l,0,duration) for l in lanes]
    valid=(not proof['a_only'] and not proof['b_only'] and not proof['different_shared'] and not proof['source_a_only']
           and not proof['source_b_only'] and a['raw_digest']==b['raw_digest']
           and all(not s['mask_intensity_violations'] and not s['extra_packet_class'] for s in summaries)
           and (req["comparison"]!="fixed" or match) and not any(l.get("failures") for l in lanes))
    return dict(manifest=manifest,manifest_hash=fingerprint(manifest),duration_ms=duration,lanes=lanes,
                proof=proof,summaries=summaries,identical_opportunities=match,invariants_pass=valid,
                trace_hashes=[fingerprint(l) for l in lanes])

def _moment(l,ms):
    def last(rows,col):
        i=bisect_right(rows,ms,key=col)-1
        return rows[i] if i>=0 else None
    intent=last(l["intents"],lambda r:r[0])
    send=last(l["acks"],lambda r:r['send'])
    held=last(l["acks"],lambda r:r['ack'])
    section=last(l["sections"],lambda r:r[0])
    def detail(r,key):
        if not r:return {"rle":None,"kind":"unknown"}
        return dict(rle=_values(l,r[key]),kind=r['route'],native=r.get('native'),source_ms=r['p'],
                    sent_ms=r['send'],ack_ms=r["ack"],map_cs=r["t"],effect=r.get("effect"),instrument_cue=r.get("instrument_cue"),primary_cue=r.get("primary_cue"),brightness=r.get("wire_brightness"))
    failed_sent=last(l.get("failures",[]),lambda r:r["send"])
    failed_state=last(l.get("failures",[]),lambda r:r["failed_ms"])
    wire=detail(send,"z");state=detail(held,"z")
    if failed_sent and (not send or failed_sent["send"]>send["send"]):
        wire=dict(kind=failed_sent["route"],rle=_values(l,failed_sent["z"]),source_ms=failed_sent["p"],sent_ms=failed_sent["send"],ack_ms=None)
    if failed_state and (not held or failed_state["failed_ms"]>=held["ack"]):
        state=dict(kind="unknown",rle=None,failed_ms=failed_state["failed_ms"])
    return dict(intent={"rle":_values(l,intent[2]),"at_ms":intent[0],"id":intent[1],"pattern":intent[4]} if intent else {"rle":None},
                approved=detail(send,'base') if not failed_sent or (send and send['send']>failed_sent['send']) else {'kind':'unknown','rle':None},wire=wire,held=state,
                section=section[1] if section else None,
                last_decisions=[r for r in l["denied"] if ms-1000<r[0]<=ms][-5:])

def view(report,ms,width):
    dt=report["duration_ms"];ms=max(0,min(dt,ms))
    width=min(dt,width);start=min(max(0,ms-width//2),dt-width);end=start+width
    return dict(status="ready",duration_ms=dt,ms=ms,window=[start,end],manifest=report["manifest"],manifest_hash=report["manifest_hash"],
                trace_hashes=report['trace_hashes'],identical_opportunities=report["identical_opportunities"],
                invariants_pass=report['invariants_pass'],proof_full=report['proof'],proof=comparison(*report['lanes'],start,end),
                sides=[dict(mode=l["mode"],now=_moment(l,ms),window=lane_summary(l,start,end),whole=whole,
                            generated=l['frames'],raw_digest=l['raw_digest'],
                            primary={"state":l.get("primary_status","disabled"),"candidate_windows":len(l.get("primary_candidates",[])),
                                     "observed_frame_blocks":l.get("primary_blocks",{}),
                                     "model_acks":sum(bool(a.get("primary_cue")) for a in l["acks"])}, arrangement={"state":l.get("arrangement_status","disabled"),"candidate_windows":len(l.get("arrangement_events",[])),"model_acks":sum(bool(a.get("arrangement")) for a in l["acks"])}) for l,whole in zip(report["lanes"],report["summaries"])])

class ABLab:
    """Latest completed job in memory; one bounded subprocess; no playback or storage APIs."""
    def __init__(self):
        self.lock=threading.RLock();self.job=None;self.report=None;self.proc=None;self.status="idle";self.error=None
    def close(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:self.proc.kill()
            self.proc=None;self.job=None;self.report=None;self.status='idle';self.error=None
    def _run(self,j,pr,req):
        try:
            out,err=pr.communicate(encoded(req),timeout=MAX_JOB_S)
            if pr.returncode or len(out)>MAX_OUTPUT:raise ValueError("Расчёт прерван или превышен лимит данных." if not err else err.decode(errors="replace").strip()[-240:])
            report=json.loads(out)
            with self.lock:
                if self.job==j:self.report=report;self.status="ready";self.proc=None
        except Exception as e:
            if pr.poll() is None:pr.kill();pr.communicate()
            with self.lock:
                if self.job==j:self.status="error";self.error=str(e)[:240];self.proc=None
    def handle(self,body,state):
        if type(body) is not dict:raise ValueError("Неверный запрос A/B.")
        op=body.get("op")
        with self.lock:
            if op=="start":
                if self.status=="running":raise ValueError("Уже идёт сравнение. Отмени его перед новым.")
                req=request(body,state)
                j=secrets.token_hex(12)
                pr=subprocess.Popen([sys.executable,"-B",str(HERE),"--worker"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                self.job=j;self.proc=pr;self.report=None;self.error=None;self.status="running"
                threading.Thread(target=self._run,args=(j,pr,req),daemon=True).start()
                return {"job":j,"status":"running"}
            if op not in ("poll","cancel","view") or body.get("job")!=self.job or not self.job:raise ValueError("Неизвестный или устаревший расчёт.")
            if set(body)!=({"op","job","ms","window_ms"} if op=="view" else {"op","job"}):raise ValueError("Неверные поля запроса.")
            if op=="cancel":self.close();return {"status":"cancelled"}
            if op=="view" and self.report:
                if not exactint(body["ms"],0,MAX_S*1000) or not exactint(body["window_ms"],5000,15000):raise ValueError("Недопустимое окно времени.")
                return view(self.report,body["ms"],body["window_ms"])|{"job":self.job}
            return {"job":self.job,"status":self.status,"duration_ms":self.report["duration_ms"] if self.report else None,
                    "error":self.error}

def _guard(event,args):
    if event.startswith(("socket.","subprocess.","ctypes.dlopen")) or event in ("os.system","os.exec","os.posix_spawn","os.remove","os.rename","os.mkdir","os.chmod"):
        raise PermissionError("Offline lab: external operation forbidden")
    if event=="open":
        path,mode,flags=args
        if (mode and any(c in mode for c in "wax+")) or flags&(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC):
            raise PermissionError("Offline lab: writing files forbidden")

if __name__=="__main__" and sys.argv[1:]==["--worker"]:
    try:
        os.nice(8)
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(150,160))
        resource.setrlimit(resource.RLIMIT_AS,(768*1024*1024,768*1024*1024))
        # Frameworks are imported before the deny policy so harmless Python imports cannot look like device work.
        import ab_sim
        sys.addaudithook(_guard)
        result=encoded(worker(json.loads(sys.stdin.buffer.read(8193))))
        if len(result)>MAX_OUTPUT:raise ValueError("Слишком большой расчёт.")
        sys.stdout.buffer.write(result)
    except Exception as e:
        print(type(e).__name__+": "+str(e)[:200],file=sys.stderr);sys.exit(2)
