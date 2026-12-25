"""Prepare 0.1.2 HTDemucs 6s hue cues from one exact existing C sidecar.

Runtime submission is asynchronous and latest-only. Only the worker reads
regular files; no decoding, tensor libraries, model inference, or additions to
the original beat/section/geometry plans. Sound separation is evidence only.
"""
from collections import OrderedDict
from math import log2, isfinite
from pathlib import Path
import stat
from statistics import median
from struct import iter_unpack
from threading import Event, Lock, Thread

from instrument_cues_v2 import CueEvent, CuePlan, ERRORS
from instrument_lab import ROOT, MAX_MAP_PACKED, fingerprints, locate_primary as locate, read_json_file
from neural_catalog import UID
from neural_map import PREFIX
from primary_analysis import (EXTRACTOR, GUITAR_COLUMNS, GUITAR_HOP, HOP, LEVEL_COLUMNS, NULL_I16,
    PITCH_BIN, PITCH_COLUMNS, RATE, stereo_columns, validate_table)
import primary_analysis_cli as cli
from verified_body_0216 import POOL,ObsoletePlan,cancellation,checkpoint,checkpoint_every

VARIANT="htdemucs6-r1"
WEIGHTS="34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd"
VERSION="demucs-infer 4.4.0"
STEMS=("vocals","guitar","bass","drums","other","piano")
MAX_EVENTS=120
MIN_SEPARATION=4000
MIN_HOLD_MS=850
ROOM_TARGETS=("voice","guitar","stereo-left","stereo-right")


def _number(x,low,high):
    return type(x) in (int,float) and low<=x<=high and isfinite(x)


def _ms(samples):
    return (int(samples)*1000+RATE-1)//RATE


def _rows(block,n,columns,hop,*names):
    ix=[i for key in names for i,(col,_) in enumerate(columns) if col==key]
    if len(ix)!=len(names):raise ValueError("unknown primary feature column")
    raw=validate_table(block,n,columns,hop)
    out=[]
    for j,row in enumerate(iter_unpack("<"+"h"*len(columns),raw)):
        checkpoint_every(j,1024)
        out.append(tuple(None if row[i]==NULL_I16 else row[i]/columns[i][1] for i in ix))
    return tuple(out)


def _cue(role,kind,source,evidence,duration,*,lag=120,window=2200,delta=None):
    start=evidence+lag
    end=min(duration,start+window)
    return CueEvent(start,end,evidence,role,kind,source,delta) if end-start>=MIN_HOLD_MS else None


def pitch_cues(body,n,duration,max_events=MAX_EVENTS):
    pitch=body["pitch"]
    if pitch.get("status")!="supported" or pitch.get("method")!="librosa.pyin" or "data" not in pitch:
        return []
    rows=_rows(pitch["data"],n,PITCH_COLUMNS,PITCH_BIN,"f0_hz","model_voiced_probability","support_fraction",
               "trend_semitones")
    valid=lambda r:_number(r[0],65.,1000.) and _number(r[1],.80,1.) and _number(r[2],.38,1.)
    out=[];previous=-5000
    for i in range(8,len(rows)):
        checkpoint_every(i)
        now=(i+1)*100
        if now-previous<3600:continue
        window=rows[i-8:i+1]
        if not all(valid(r) for r in (*window[:3],*window[-3:])) or sum(map(valid,window))<8:continue
        early=[r[0] for r in window[:3]];late=[r[0] for r in window[-3:]]
        if max(12*log2(max(a)/min(a)) for a in (early,late))>2.6:continue
        delta=12*log2(median(late)/median(early));sign=1 if delta>0 else -1
        separation=12*log2(min(late)/max(early) if sign==1 else min(early)/max(late))
        if not 1.8<=abs(delta)<=8.4 or separation<.8 or not _number(window[-1][3],-10.,10.) or sign*window[-1][3]<.8:
            continue
        e=_cue("voice","pitch-up" if sign==1 else "pitch-down","primary-6s-pyin",now,duration,delta=round(delta,2))
        if e is not None:out.append(e);previous=now
        if len(out)>=max_events:break
    return out


def _level(v,rms=-52.,relative=-23.):
    return _number(v[0],rms,20.) and _number(v[1],relative,40.)


def guitar_cues(body,n,duration,max_events=MAX_EVENTS):
    guitar=body["sources"]["guitar"]
    sig=guitar["guitar_signature"]
    if sig.get("status")!="spectral-evidence":return []
    rows=_rows(guitar["dynamics"],n,LEVEL_COLUMNS,HOP,"rms_dbfs","relative_mix_db")
    tone=_rows(sig["data"],n,GUITAR_COLUMNS,GUITAR_HOP,"peak_tonality")
    def tonal(first,last):
        x=tone[first//100:max(first//100,(last+99)//100)]
        return len(x)>=6 and sum(_number(row[0],.40,1.) for row in x)>=.65*len(x)
    def strong(first,last,share):
        x=rows[first//40:max(first//40,(last+39)//40)]
        return len(x)>=8 and sum(_level(r) for r in x)>=share*len(x)
    def sustained_end(confirmed,end):
        # Keep this one cue eligible only while the supplied guitar stays
        # strong and tonal, up to 5.6 s. One permitted ACK is enough; the
        # engine never creates new frames to hold it. This is causal onset
        # evidence with an offline expiry bound, not the label of a solo.
        last=confirmed
        for stop in range(confirmed+400,min(end,confirmed+5600)+1,400):
            if not strong(max(0,stop-800),stop,.72) or not tonal(max(0,stop-800),stop):break
            last=stop
        return last
    out=[]
    for section in guitar["activity_spans"]:
        checkpoint()
        start,end,confirm=(_ms(section[k]) for k in ("start_sample","end_sample","entry_confirmed_sample"))
        if end-start<2100:continue
        evidence=max(confirm,start+880)
        if not strong(evidence-800,evidence,.77) or not tonal(evidence-800,evidence):continue
        e=_cue("guitar","guitar-entry","primary-6s-guitar",evidence,
               sustained_end(evidence,min(duration,end)),window=5600)
        if e is not None:out.append(e)
        if len(out)>=max_events:break
    recurrence=sig.get("recurrence")
    if type(recurrence) is not list or len(recurrence)>240:raise ValueError("invalid guitar recurrence")
    for clue in recurrence:
        checkpoint()
        if (type(clue) is not dict or clue.get("kind")!="riff-like-recurrence"
                or not _number(clue.get("similarity"),.90,1.)):
            continue
        a,b,ref,evidence=(clue.get(k) for k in ("start_sample","end_sample","reference_start_sample","evidence_ready_sample"))
        if (any(type(x) is not int for x in (a,b,ref,evidence)) or not 0<=ref<a<b==evidence<=n
                or not 62000<=b-a<=75500 or ref+(b-a)>a):
            continue
        start,confirmed=_ms(a),_ms(evidence)
        # The repeat is recognized only after its final bin; avoid pointing
        # to a part that has already ended when making an optional accent.
        if not strong(start,confirmed,.74) or not tonal(start,confirmed) or not strong(confirmed-360,confirmed,.72):
            continue
        e=_cue("guitar","guitar-repeat","primary-6s-guitar",confirmed,
               sustained_end(confirmed,duration),window=5600)
        if e is not None:out.append(e)
        if len(out)>=max_events*2:break
    return out


def stereo_cues(body,n,duration,max_events=MAX_EVENTS):
    mix=body["sources"]["mix"]
    if mix.get("full_stereo") is not True or mix["summary"].get("stereo_kind")!="stereo-variable":
        return []
    rows=_rows(mix["stereo"],n,stereo_columns(True),HOP,
               "wide_pan_causal400ms","wide_width_causal400ms","wide_correlation_causal400ms")
    level=_rows(mix["dynamics"],n,LEVEL_COLUMNS,HOP,"rms_dbfs")
    out=[];direction=0;run=0;since=-10000
    for i,((balance,width,corr),(db,)) in enumerate(zip(rows,level)):
        checkpoint_every(i)
        stable=(_number(balance,-1.,1.) and _number(width,.075,.76)
                and _number(corr,-.22,1.) and _number(db,-49.,20.))
        now=(-1 if balance<=-.18 else 1 if balance>=.18 else 0) if stable else 0
        run=run+1 if now and now==direction else 1 if now else 0
        direction=now
        evidence=(i+1)*40
        if run!=21 or evidence-since<5200:continue
        side="stereo-left" if now<0 else "stereo-right"
        e=_cue(side,side,"primary-6s-stereo",evidence,duration)
        if e is not None:out.append(e);since=evidence
        if len(out)>=max_events:break
    return out


def make_primary_plan(track,uid,body,*,long_duration=None):
    """Build an immutable compact plan; validated exact sidecar is the caller's input."""
    n=body["timebase"]["frames"];duration=n*1000//RATE
    max_events=MAX_EVENTS if long_duration is None else max(MAX_EVENTS,int(long_duration/3.6)+2)
    options=pitch_cues(body,n,duration,max_events)+guitar_cues(body,n,duration,max_events)+stereo_cues(body,n,duration,max_events)
    rank={"primary-6s-pyin":0,"primary-6s-guitar":1,"primary-6s-stereo":2}
    # Neighbouring hooks are kept sparse. A strong tonal/pitch cue may win
    # within an already simultaneous group; no cue is ever moved earlier.
    options.sort(key=lambda e:(e.start_ms,rank[e.source],e.kind))
    kept=[]
    for e in options:
        if kept and e.start_ms-kept[-1].start_ms<MIN_SEPARATION:
            if (MIN_HOLD_MS<=e.start_ms-kept[-1].start_ms and e.start_ms<kept[-1].end_ms
                    and rank[e.source]<rank[kept[-1].source]
                    and (len(kept)<2 or e.start_ms-kept[-2].start_ms>=MIN_SEPARATION)):
                kept[-1]=e
            continue
        kept.append(e)
        if len(kept)>=max_events:break
    return CuePlan(track,uid,tuple(kept),tuple(e.start_ms for e in kept))


def _stamp(path,limit):
    x=Path(path).lstat()
    if not stat.S_ISREG(x.st_mode) or not 0<x.st_size<=limit:raise ValueError("untrusted primary input shape")
    return x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns,x.st_ctime_ns


def _asset_key(path,song):
    sidecar=_stamp(path,cli.MAX_PACKED)
    try:
        resolved=song.audio.resolve(strict=True)
        if song.audio.suffix.lower()!=".flac" and resolved!=song.audio:return "stale",None
        source=cli.stamp(resolved,2*1024**3)
        maps=tuple(_stamp(p,MAX_MAP_PACKED) for p in song.maps.values())
    except (AttributeError,*ERRORS):
        return "stale",None
    return "ready",(sidecar,tuple(sorted(source.items())),maps)


class SourceChanged(Exception):pass

class PrimaryCueView:
    def __init__(self,root=ROOT,home=None,*,plan_builder=make_primary_plan,plan_has=lambda plan:bool(plan.events),share_role=None):
        self.plan_builder=plan_builder
        self.share_role=share_role if share_role is not None else "primary" if plan_builder is make_primary_plan else None
        self.plan_has=plan_has
        self.root=Path(root)
        self.use_explicit_recovery=home is None
        self.home=Path(home) if home is not None else self.root.parent/"primary-analysis-v1"/VARIANT
        self.cache=OrderedDict()
        self.lock=Lock()

    def ready_plan(self,track,*,uid):
        if (type(track) is not str or not track.startswith(PREFIX) or not 0<len(track)-len(PREFIX)<=512
                or not track.isprintable() or type(uid) is not str or not UID.fullmatch(uid)):
            return "waiting",None
        try:song=locate(track.removeprefix(PREFIX),self.root)
        except ERRORS:return "invalid",None
        if song.uid!=uid:return "stale",None
        # Exact UID sample clock, not rounded millisecond metadata.
        if int(uid.rsplit("-",1)[1])>1200*8000:
            return self._long_ready(track,song)
        path=self.home/(uid+".json.z")
        variant=VARIANT;recovery=None
        try:
            if self.home.resolve()!=self.home.absolute():return "invalid",None
            if self.use_explicit_recovery:
                from recovery_assets_0214 import APPROVED,resolve_recovery,bind_audio
                if uid in APPROVED and song.name==APPROVED[uid]["name"]:
                    # Exact recovered MP3 is a verified source even when a
                    # later authorized genuine r1 becomes available.
                    song=bind_audio(self.root,song)
                    try:path.lstat()
                    except FileNotFoundError:
                        alternative=resolve_recovery(self.root,song)
                        if alternative is None:return "missing",None
                        song,path,recovery=alternative;variant=recovery["variant"]
                else:
                    from supplemental_catalog_0215 import APPROVED as SUPPLEMENTAL,c_only_status
                    if uid in SUPPLEMENTAL and song.name==SUPPLEMENTAL[uid]["name"]:
                        try:path.lstat()
                        except FileNotFoundError:
                            reason=c_only_status(self.root,song)
                            if reason is not None:return reason,None
            if song.audio is None:return "stale",None
            status,stamp=_asset_key(path,song)
        except FileNotFoundError:return "missing",None
        except ERRORS:return "invalid",None
        if status!="ready":return status,None
        key=(track,uid,variant,stamp)
        with self.lock:
            old=self.cache.get(key)
            if old is not None:self.cache.move_to_end(key);return old
        try:
            def verify():
                if recovery is not None:
                    from recovery_assets_0214 import recovery_proof
                    from instrument_lab import file_digest
                    if file_digest(path,cli.MAX_PACKED)!=recovery["sha256"]:raise ValueError("recovery sidecar hash")
                body=cli.validate(read_json_file(path,cli.MAX_PACKED,compressed=True,raw_limit=cli.MAX_RAW),song,variant)
                if (body["extractor"]!=EXTRACTOR or body["alignment"]["status"]!="supported"
                        or set(body["sources"])!=set(("mix",*STEMS))
                        or any(body["sources"][r]["provenance"].get("model")!="6s"
                            or body["sources"][r]["provenance"].get("version")!=VERSION
                            or body["sources"][r]["provenance"].get("weights_sha256")!=WEIGHTS for r in STEMS)):
                    raise ValueError("primary proof")
                if (body["identity"]["original_audio"]!=dict(stamp[1])
                        or body["identity"]["maps"]!=fingerprints(song)
                        or _asset_key(path,song)!=("ready",stamp)):
                    raise SourceChanged
                weak=recovery_proof(body,recovery) if recovery is not None else ()
                return body,weak
            body,weak=POOL.get((str(self.root),str(path),key,recovery["sha256"] if recovery is not None else None),self.share_role,verify)
            if _asset_key(path,song)!=("ready",stamp):return "stale",None
            checkpoint()
            plan=self.plan_builder(track,uid,body)
            checkpoint()
            if recovery is not None:
                from recovery_assets_0214 import restrict_plan
                plan=restrict_plan(plan,weak)
            result=("ready" if self.plan_has(plan) else "no-supported-cues",plan)
        except (FileNotFoundError,SourceChanged):return "stale",None
        except ERRORS:return "invalid",None
        with self.lock:
            self.cache[key]=result
            self.cache.move_to_end(key)
            while len(self.cache)>8:self.cache.popitem(last=False)
        return result

    def _long_ready(self,track,song):
        from long_ready_0215 import identity,asset_key,load_body,signed
        try:
            q=identity(song,self.root)
            if q is None:return "missing",None
            song,entry,caps=q
            path,stamp=asset_key(song,entry,caps,self.root)
            key=(track,song.uid,"long-r1",stamp,entry["primary_sha"])
            with self.lock:
                old=self.cache.get(key)
                if old is not None:self.cache.move_to_end(key);return old
            body,_=POOL.get((str(self.root),str(path),key,signed(entry)),self.share_role,
                            lambda:load_body(song,entry,caps,self.root))
            if asset_key(song,entry,caps,self.root)!=(path,stamp):return "stale",None
            checkpoint()
            plan=self.plan_builder(track,song.uid,body,long_duration=body["timebase"]["frames"]/RATE)
            checkpoint()
            result=("ready" if self.plan_has(plan) else "no-supported-cues",plan)
        except FileNotFoundError:return "missing",None
        except ERRORS:return "invalid",None
        with self.lock:
            self.cache[key]=result;self.cache.move_to_end(key)
            while len(self.cache)>8:self.cache.popitem(last=False)
        return result
    def loader(self):
        return PrimaryCueLoader(self)


class PrimaryCueLoader:
    """One newest track request, generation-checked result and slow worker polling."""
    def __init__(self,view,refresh=4.0):
        self.view=view;self.refresh=refresh
        self.lock=Lock();self.wake=Event();self.stop=Event()
        self.key=None;self.generation=0;self.invalidations=0;self.selection=("waiting",None)
        self.worker=Thread(target=self._run,name="primary-6s-cues",daemon=True)
        self.worker.start()

    def observe(self,track,uid):
        key=(track,uid) if type(track) is str and type(uid) is str else None
        with self.lock:
            if key!=self.key:
                self.key=key;self.generation+=1
                self.selection=("loading" if key else "waiting",None)
                self.wake.set()
            return self.selection

    def invalidate(self):
        """Hard identity transition, unlike temporary loss of mapping."""
        with self.lock:
            self.invalidations+=1
            self.generation+=1
            self.key=None
            self.selection=("waiting",None)
            self.wake.set()

    def current(self,track,uid):
        with self.lock:
            return self.selection if self.key==(track,uid) else ("waiting",None)

    def _run(self):
        while not self.stop.is_set():
            self.wake.wait(self.refresh);self.wake.clear()
            if self.stop.is_set():return
            with self.lock:
                key=self.key;generation=self.generation;invalidations=self.invalidations
            if key is None:continue
            def obsolete():
                with self.lock:
                    return (self.stop.is_set() or self.invalidations!=invalidations
                            or (self.key is not None and self.key!=key))
            try:
                with cancellation(obsolete):
                    result=self.view.ready_plan(key[0],uid=key[1])
            except ObsoletePlan:
                # New identity queued by observe(); never publish old plan.
                continue
            except ERRORS:result=("invalid",None)
            with self.lock:
                if self.key==key and self.generation==generation:
                    self.selection=result

    def close(self):
        self.stop.set();self.wake.set()
        self.worker.join(timeout=.15)
