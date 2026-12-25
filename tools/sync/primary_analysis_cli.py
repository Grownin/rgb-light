#!/usr/bin/env python3
"""Explicit one-recording primary analysis for a local RGB Light profile.

Local FLAC/WAV and existing maps only. This never plays, separates, installs,
contacts the network or overwrites a prior result or an original map.
"""
from profile_paths import DATA_HOME
from argparse import ArgumentParser
from contextlib import ExitStack, closing, nullcontext
import errno
import fcntl
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zlib

from verified_body_0216 import checkpoint, checkpoint_every
from instrument_lab import (MAX_MAP_PACKED, ROOT, file_digest, fingerprints, locate, read_json_file)
from neural_map import PREFIX, validate as validate_c
from primary_analysis import (SCHEMA,EXTRACTOR,LEGACY_EXTRACTORS,RATE,HOP,MAX_SAMPLES,MAX_TRACK_S,DRUMS,ROLES,GUITARS,
    LEVEL_COLUMNS,PITCH_COLUMNS,PITCH_BIN,GUITAR_HOP,GUITAR_COLUMNS,activation_table,
    analyze_pitch,analyze_source,guitar_signature,is_digest,
    rhythm_diagnostics,stereo_columns,unpack_table,validate_table)

PROFILE=DATA_HOME
HERE=Path(__file__).resolve().parents[2]
STORE=PROFILE/"primary-analysis-v1"
WORK=PROFILE/"primary-work"
MAX_RAW=88*1024**2
MAX_PACKED=48*1024**2
MAX_WAV=16*MAX_SAMPLES+65536
MAX_MANIFEST=2*1024**2
MAX_ACTIVATIONS=32*1024**2
VARIANT=re.compile(r"[a-z0-9][a-z0-9_-]{0,31}\Z")


def fmt_path(value):
    p=Path(value).expanduser()
    if not p.is_absolute():p=Path.cwd()/p
    return p


def recording_name(s):
    return s.removeprefix(PREFIX)


def isolated(*,writing=False):
    if (not (HERE/"BETA-VERSION").is_file() or (HERE/"BETA-VERSION").read_text().strip()!="0.2.24-beta"
            or ROOT!=PROFILE/"pilot" or not PROFILE.is_dir() or PROFILE.resolve()!=PROFILE
            or STORE.resolve()!=STORE or WORK.resolve()!=WORK):
        raise ValueError("expected this RGB Light release and a separate configured profile")
    if writing:
        if shutil.disk_usage(PROFILE).free < 768*1024**2:
            raise ValueError("need at least 768 MiB free in the isolated analysis profile")
        WORK.mkdir(mode=0o700,exist_ok=True)


def stamp(path,limit):
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:
        raise ValueError("missing or oversized regular input")
    return dict(bytes=st.st_size,mtime_ns=st.st_mtime_ns,ctime_ns=st.st_ctime_ns,
                dev=st.st_dev,inode=st.st_ino)


def local_scope():
    # Defence in depth: original files and supplied model outputs are always read-only.
    def opened(fd):
        name=os.readlink(f"/proc/self/fd/{fd}")
        if not name.startswith("/") or name.endswith(" (deleted)"):
            raise OSError("could not verify an open path in the isolated analysis profile")
        return Path(name)
    def check(arg,dir_fd=-1):
        p=opened(arg) if type(arg) is int else Path(os.fsdecode(arg))
        # shutil.rmtree normally uses a directory descriptor and relative
        # child names. Resolve that exact directory, never the current cwd.
        if not p.is_absolute() and type(dir_fd) is int and dir_fd>=0:
            p=opened(dir_fd)/p
        p=p.resolve()
        if p==Path("/dev/null"):return
        if not any(p==x or x in p.parents for x in (STORE,WORK)):
            raise OSError(f"write outside the 0.1.2 primary analysis profile: {p}")
    def audit(event,args):
        if event.startswith(("socket.","urllib.")):
            raise RuntimeError("primary analysis is offline")
        if event=="subprocess.Popen":
            exe,argv,*_=args
            if (os.fspath(exe)!="ffmpeg" or type(argv) not in (list,tuple)
                    or (list(argv)!=["ffmpeg","-version"] and
                        ("-protocol_whitelist" not in argv
                         or argv[argv.index("-protocol_whitelist")+1]!="file"))):
                raise RuntimeError("unexpected external process")
        elif event=="open" and type(args[2]) is int:
            if args[2]&(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND):check(args[0])
        elif event in ("os.remove","os.rmdir","os.mkdir","os.chmod","os.utime"):
            check(args[0],args[-1])
        elif event=="os.truncate":
            check(args[0])
        elif event in ("os.rename","os.link"):
            check(args[0],args[2]);check(args[1],args[3])
        elif event=="os.symlink":
            raise OSError("primary analysis does not publish symlinks")
    sys.addaudithook(audit)


def cpu_config():
    allowed=os.sched_getaffinity(0)
    if allowed:os.sched_setaffinity(0,{max(allowed)})
    if os.nice(0)<17:os.nice(17-os.nice(0))
    sys.dont_write_bytecode=True
    for key in ("OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS","NUMBA_NUM_THREADS",
                "NUMEXPR_NUM_THREADS","VECLIB_MAXIMUM_THREADS"):
        os.environ[key]="1"
    os.environ.update(PYTHONDONTWRITEBYTECODE="1",NUMBA_CACHE_DIR=str(WORK/"numba"),
                      XDG_CACHE_HOME=str(WORK/"cache"),MPLCONFIGDIR=str(WORK/"cache"),
                      TMPDIR=str(WORK),HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")


def ff(path):
    return ["ffmpeg","-nostdin","-hide_banner","-v","error","-protocol_whitelist","file",
            "-threads","1","-i",os.fspath(path),"-map","0:a:0","-vn"]


def exact_flac(path,uid):
    """Streaming native decoded SHA + original mono-8k sample-count identity."""
    import soundfile as sf
    if path.suffix.lower()!=".flac":raise ValueError("an exact catalogue FLAC is required")
    before=stamp(path,2*1024**3)
    info=sf.info(path)
    if (info.format!="FLAC" or info.channels!=2 or not 8000<=info.samplerate<=192000
            or not 0<info.frames<=info.samplerate*MAX_TRACK_S):
        raise ValueError("expected bounded two-channel FLAC")
    expected=info.frames*info.channels*4
    digest=hashlib.sha256();total=0
    with subprocess.Popen(ff(path)+["-f","s32le","-"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        while block:=proc.stdout.read(512*1024):
            total+=len(block)
            if total>expected:
                proc.kill();raise ValueError("native PCM length changed")
            digest.update(block)
        if proc.wait(timeout=15) or total!=expected:raise ValueError("native PCM decode incomplete")
    old=subprocess.check_output(ff(path)+["-ac","1","-ar","8000","-f","s16le","-"],
                                timeout=130,stderr=subprocess.DEVNULL)
    if len(old)%2 or digest.hexdigest()+"-"+str(len(old)//2)!=uid or stamp(path,2*1024**3)!=before:
        raise ValueError("recording does not match the exact existing decoded audio UID")
    return before,dict(rate=info.samplerate,frames=info.frames,channels=info.channels,subtype=info.subtype)


class PCM:
    """Seekable validated local stereo WAV. Returns canonical normalized float samples."""
    def __init__(self,path,frames=None):
        import soundfile as sf
        self.path=Path(path).resolve(strict=True)
        if self.path.suffix.lower()!=".wav":raise ValueError("only supplied WAV audio is accepted here")
        self.before=stamp(self.path,MAX_WAV)
        self.f=sf.SoundFile(self.path,mode="r")
        self.n=len(self.f)
        if (self.f.format not in ("WAV","WAVEX","RF64") or self.f.channels!=2
                or self.f.samplerate!=RATE or self.f.subtype not in ("PCM_16","PCM_24","PCM_32","FLOAT","DOUBLE")
                or not 0<self.n<=MAX_SAMPLES or (frames is not None and frames!=self.n)):
            self.close()
            raise ValueError("WAV must be exactly aligned stereo at 44.1 kHz")
        self.subtype=self.f.subtype

    def __call__(self,start,n):
        if not 0<=start<=self.n or not 0<=n<=self.n-start:raise ValueError("invalid WAV read bounds")
        self.f.seek(start)
        x=self.f.read(n,dtype="float32",always_2d=True)
        if x.shape!=(n,2):raise ValueError("truncated WAV")
        return x

    def verify(self):
        if stamp(self.path,MAX_WAV)!=self.before:raise ValueError("WAV changed while analyzing")

    def close(self):self.f.close()


def same_mix(ref,other):
    """Exact sample alignment at ≤ one PCM16 code of rounding; no offset/gain fit."""
    import numpy as np
    if ref.n!=other.n:raise ValueError("provided mix sample count differs")
    error=0.;max_error=0.;digest=hashlib.sha256()
    for start in range(0,ref.n,262144):
        size=min(262144,ref.n-start)
        canonical=ref(start,size)
        digest.update(canonical.astype("<f4",copy=False).tobytes(order="C"))
        delta=canonical.astype(np.float64)-other(start,size)
        if not np.isfinite(delta).all():raise ValueError("non-finite supplied mix")
        max_error=max(max_error,float(np.abs(delta).max(initial=0.)))
        if max_error>1/32768.+2e-7:raise ValueError("provided mix differs from exact source PCM")
        error+=float(np.sum(delta*delta))
    ref.verify();other.verify()
    return dict(method="whole-recording samplewise equivalence, no offset or gain",
                max_abs_error=round(max_error,10),rms_error=round(math.sqrt(error/(2*ref.n)),10),canonical_pcm_f32le_sha256=digest.hexdigest())


def closure(mix,selected):
    """Check alignment of a declared complete set; never shift timestamps."""
    import numpy as np
    from scipy.signal import correlate
    n=min(44100,mix.n)
    radius=min(round(RATE*.045),n//5)
    metrics=[]
    for start in sorted({round((mix.n-n)*i/8) for i in (0,1,2,4,6,7,8)}):
        x=mix(start,n).astype(np.float64)
        rms=float(np.sqrt(np.mean(x*x)))
        if rms<.002:continue
        y=np.zeros_like(x)
        for pcm in selected:y+=pcm(start,n)
        resid=float(np.sqrt(np.mean((x-y)**2)))/rms
        x-=x.mean(axis=0);y-=y.mean(axis=0)
        scale=float(np.linalg.norm(x)*np.linalg.norm(y))
        if not math.isfinite(scale) or scale<1e-9:raise ValueError("complete stem sum lacks mix evidence")
        allcorr=sum(correlate(x[:,k],y[:,k],mode="full",method="fft") for k in (0,1))/scale
        near=allcorr[n-1-radius:n+radius]
        maximum=float(np.max(near));metrics_zero=float(near[radius])
        # Prefer zero/closest plausible lag for almost periodic anchored clips.
        candidates=np.flatnonzero(near>=maximum-.004)
        best=min((int(i) for i in candidates),key=lambda i:abs(i-radius))
        lag=(best-radius)*1000/RATE
        metrics.append(dict(start_sample=start,length_samples=n,lag_ms=round(lag,3),
                            zero_corr=round(max(-1.,min(1.,metrics_zero)),4),relative_residual_rms=round(resid,4)))
    if not metrics:return dict(status="inconclusive-silent",windows=[])
    if (any(abs(r["lag_ms"])>12 for r in metrics)
            or sorted(r["zero_corr"] for r in metrics)[len(metrics)//2]<.65
            or min(r["zero_corr"] for r in metrics)<.38):
        raise ValueError("declared complete stem sum does not align to this mix")
    return dict(status="supported",windows=metrics,basis="sampled reconstruction; not separation accuracy")


def _tag(x):
    return type(x) is str and 0<len(x)<=128 and x.isprintable()


def stems_from(args,uid):
    if args.manifest is not None:
        if any(x is not None for x in (args.stem_dir,args.model,args.model_version,args.weights_sha256)) or args.complete_partition:
            raise ValueError("use either --manifest or --stem-dir options")
        mp=fmt_path(args.manifest).resolve(strict=True)
        body=read_json_file(mp,MAX_MANIFEST)
        if (type(body) is not dict or set(body)!={"schema","uid","complete_partition","stems"}
                or type(body["schema"]) is not int or body["schema"]!=1 or body["uid"]!=uid
                or type(body["complete_partition"]) is not bool or type(body["stems"]) is not list
                or not 1<=len(body["stems"])<=len(ROLES)):
            raise ValueError("stem manifest identity")
        supplied=body["stems"];complete=body["complete_partition"];base=mp.parent
    elif args.stem_dir is not None:
        base=fmt_path(args.stem_dir).resolve(strict=True)
        if not base.is_dir() or not _tag(args.model) or not _tag(args.model_version):
            raise ValueError("--stem-dir also requires --model and --model-version")
        if args.weights_sha256 is not None and not is_digest(args.weights_sha256):raise ValueError("invalid model weights SHA")
        supplied=[dict(role=r,path=r+".wav",sha256=None,model=args.model,version=args.model_version,
                       weights_sha256=args.weights_sha256) for r in ROLES if (base/(r+".wav")).is_file()]
        if not supplied:raise ValueError("no recognized explicit WAV stems in this directory")
        complete=args.complete_partition
    else:
        if any(x is not None for x in (args.model,args.model_version,args.weights_sha256)) or args.complete_partition:
            raise ValueError("no stem directory given")
        return {},False
    out={}
    for item in supplied:
        if (type(item) is not dict or set(item)!={"role","path","sha256","model","version","weights_sha256"}
                or item["role"] not in ROLES or item["role"] in out or not _tag(item["model"]) or not _tag(item["version"])
                or type(item["path"]) is not str or not 0<len(item["path"])<=8192
                or not item["path"].isprintable()
                or (item["sha256"] is not None and not is_digest(item["sha256"]))
                or (item["weights_sha256"] is not None and not is_digest(item["weights_sha256"]))):
            raise ValueError("invalid stem manifest row")
        if args.manifest is not None and not is_digest(item["sha256"]):raise ValueError("manifest WAV must include exact file SHA")
        src=Path(item["path"]).expanduser()
        provided_abs=src.is_absolute()
        src=(base/src).resolve(strict=True)
        if not provided_abs and base not in src.parents:raise ValueError("relative stem outside manifest directory")
        if src.suffix.lower()!=".wav" or src in [v["resolved"] for v in out.values()]:
            raise ValueError("independent WAV required for each separate stem")
        out[item["role"]]=item|dict(resolved=src,before=stamp(src,MAX_WAV))
    if complete and ("drums" not in out or "bass" not in out or "vocals" not in out or len(out)<4):
        raise ValueError("complete stem partition lacks required source groups")
    return out,complete


def _exact_c(song):
    m=read_json_file(song.c,MAX_MAP_PACKED,compressed=True,raw_limit=8*1024**2)
    return validate_c(m,song.uid,int(song.uid.rsplit("-",1)[1])/8000)


def analyze_song(args, *, workspace=None):
    name=recording_name(args.track)
    song=locate(name)
    if song.audio is None or song.duration_ms>MAX_TRACK_S*1000:raise ValueError("track outside the bounded offline pilot")
    src=song.audio.resolve(strict=True)
    start_identity=stamp(src,2*1024**3)
    maps=fingerprints(song);c=_exact_c(song)
    provided=fmt_path(args.mix).resolve(strict=True) if args.mix else src
    if provided.suffix.lower() not in (".flac",".wav"):raise ValueError("provided mix must be local FLAC or WAV")
    verified_original,native=exact_flac(src,song.uid)
    if verified_original!=start_identity:raise ValueError("source changed before analysis")
    decode_path=provided if provided.suffix.lower()==".flac" else src
    decode_identity=stamp(decode_path,2*1024**3)
    if decode_path!=src:exact_flac(decode_path,song.uid)
    selected,complete=stems_from(args,song.uid)
    if args.activations:
        p=fmt_path(args.activations).resolve(strict=True)
        raw_activations=read_json_file(p,MAX_ACTIVATIONS)
        activation_sha=file_digest(p,MAX_ACTIVATIONS)
    else:raw_activations=activation_sha=None
    timings={};phase=time.monotonic()
    if workspace is not None:
        workspace=Path(workspace)
        if not workspace.is_dir() or workspace.resolve()!=workspace or WORK not in workspace.parents:
            raise ValueError("scoped batch workspace must be inside the isolated primary-work")
        if (workspace/"canonical.wav").exists() or (workspace/"canonical.wav").is_symlink():
            raise ValueError("refusing to replace a prior canonical WAV")
    manager=(tempfile.TemporaryDirectory(prefix="one-track-",dir=WORK) if workspace is None
             else nullcontext(workspace))
    with manager as tmp,ExitStack() as st:
        rendered=Path(tmp)/"canonical.wav"
        subprocess.run(ff(decode_path)+["-ac","2","-ar",str(RATE),"-map_metadata","-1",
                           "-c:a","pcm_s24le","-f","wav",os.fspath(rendered)],
                       timeout=160,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        canonical=st.enter_context(closing(PCM(rendered)))
        n=canonical.n
        if abs(n/RATE-int(song.uid.rsplit("-",1)[1])/8000)>.001:
            raise ValueError("canonical duration and original map diverge")
        if provided.suffix.lower()==".wav":
            mix=st.enter_context(closing(PCM(provided,n)))
            equivalence=same_mix(canonical,mix)
            mix_sha=file_digest(mix.path,MAX_WAV)
        else:
            mix=canonical;equivalence=None;mix_sha=None
        timings["canonical_mix_s"]=round(time.monotonic()-phase,3);phase=time.monotonic()
        split=st.enter_context(ExitStack())
        checks=[split.enter_context(closing(PCM(v["resolved"],n))) for v in selected.values()] if complete else None
        align=closure(mix,checks) if checks else dict(status="supplied-timestamps-only" if selected else "mix-only",windows=[])
        split.close()
        timings["stem_alignment_s"]=round(time.monotonic()-phase,3);phase=time.monotonic()
        mix_result=analyze_source(mix,n)
        sources={"mix":mix_result.public|dict(provenance=dict(format=mix.subtype,
                    basis="source FLAC decoded to canonical stereo",supplied_wav_sha256=mix_sha,
                    supplied_mix_check=equivalence))}
        pitch=dict(status="unknown",reason="no separated vocals")
        for role,item in selected.items():
            digest=file_digest(item["resolved"],MAX_WAV)
            if item["sha256"] is not None and item["sha256"]!=digest:
                raise ValueError("supplied stem file differs from manifest SHA")
            with closing(PCM(item["resolved"],n)) as read:
                result=analyze_source(read,n,role=role,mix_power=mix_result.power)
                meta=dict(model=item["model"],version=item["version"],weights_sha256=item["weights_sha256"],
                          wav_sha256=digest,format=read.subtype,basis="declared separated source, not a classifier")
                sources[role]=result.public|dict(provenance=meta)
                if role in GUITARS:
                    sources[role]["guitar_signature"]=guitar_signature(read,n,role,result.power,mix_result.power)
                if role=="vocals":
                    if args.no_pitch:
                        pitch=dict(status="unknown",reason="pitch was explicitly not analyzed")
                    elif align["status"]=="inconclusive-silent":
                        pitch=dict(status="unknown",reason="no reconstructible signal for alignment")
                    else:
                        pitch=analyze_pitch(read,n,result.power,mix_result.power)
                        pitch["status"]=pitch["stats"]["status"]
                read.verify()
            if stamp(item["resolved"],MAX_WAV)!=item["before"]:
                raise ValueError("supplied source changed during analysis")
        mix.verify();canonical.verify()
        timings["features_and_pitch_s"]=round(time.monotonic()-phase,3)
        canonical_pcm_sha=equivalence["canonical_pcm_f32le_sha256"] if equivalence is not None else mix_result.public["pcm_f32le_sha256"]
    if (fingerprints(song)!=maps or stamp(src,2*1024**3)!=verified_original
            or stamp(decode_path,2*1024**3)!=decode_identity):
        raise ValueError("original recording or map was changed; result not published")
    if args.activations and file_digest(p,MAX_ACTIVATIONS)!=activation_sha:
        raise ValueError("activation inputs changed")
    diagnostics=rhythm_diagnostics(c)
    if raw_activations is not None:diagnostics["raw_activations"]=activation_table(raw_activations,song.uid,n)
    decoder=subprocess.check_output(["ffmpeg","-version"],timeout=5,text=True).splitlines()[0][:240]
    body=dict(schema=SCHEMA,extractor=EXTRACTOR,uid=song.uid,track=song.name,variant=args.variant,
              timebase=dict(rate=RATE,frames=n,hop_samples=HOP,frame_stamp="sample ranges [start,end)"),
              identity=dict(original_audio=verified_original,native_flac=native,canonical_pcm_f32le_sha256=canonical_pcm_sha,
                            maps=maps,legacy_rate=8000,legacy_samples=int(song.uid.rsplit("-",1)[1])),
              provenance=dict(decoder=decoder,numpy=version("numpy"),scipy=version("scipy"),
                              soundfile=version("soundfile"),librosa=version("librosa") if "method" in pitch else None,
                              separator_ran=False,activation_manifest_sha256=activation_sha),
              alignment=align,sources=sources,pitch=pitch,rhythm=diagnostics,
              guitar=dict(status="separate-source-evidence" if any(k in sources for k in GUITARS) else "unknown",
                          sources=[k for k in GUITARS if k in sources],presence_probability=None,
                          basis="only explicit guitar separator roles; never inferred from other or solo"),
              timings=timings)
    return body,song


def _stamp_valid(d):
    return (type(d) is dict and set(d)=={"bytes","mtime_ns","ctime_ns","dev","inode"}
            and all(type(x) is int and x>=0 for x in d.values()) and d["bytes"]>0)


def validate(body,song,variant,*,max_samples=None):
    if (type(body) is not dict or set(body)!={"schema","extractor","uid","track","variant","timebase",
            "identity","provenance","alignment","sources","pitch","rhythm","guitar","timings"}
            or type(body["schema"]) is not int or body["schema"]!=SCHEMA
            or body["extractor"] not in (EXTRACTOR,*LEGACY_EXTRACTORS) or body["uid"]!=song.uid or body["track"]!=song.name
            or body["variant"]!=variant):
        raise ValueError("sidecar identity")
    t=body["timebase"];n=t["frames"];i=body["identity"]
    cap=MAX_SAMPLES
    if max_samples is not None:
        # Explicit long route only; callers must derive bound from verified
        # exact UID, never global process cap or arbitrary variant.
        exact_long_cap=(int(song.uid.rsplit("-",1)[1])*RATE+7999)//8000+45
        if variant!="htdemucs6-long-r1" or type(max_samples) is not int or max_samples!=exact_long_cap or not MAX_SAMPLES<max_samples<=5101*RATE:
            raise ValueError("unapproved long validation cap")
        cap=max_samples
    if (type(n) is not int or not 0<n<=cap or t["rate"]!=RATE or t["hop_samples"]!=HOP
            or not _stamp_valid(i["original_audio"]) or not is_digest(i["canonical_pcm_f32le_sha256"])
            or i["legacy_rate"]!=8000 or i["legacy_samples"]!=int(song.uid.rsplit("-",1)[1])
            or abs(n/RATE-i["legacy_samples"]/8000)>.001
            or set(i["maps"])!={"b","c","light"} or not all(is_digest(x) for x in i["maps"].values())):
        raise ValueError("sidecar clock/source")
    if (type(body["sources"]) is not dict or "mix" not in body["sources"]
            or set(body["sources"])-set(("mix",*ROLES)) or type(body["rhythm"]) is not dict
            or body["rhythm"].get("tick_rate")!=100):
        raise ValueError("sidecar sources")
    for role,rs in body["sources"].items():
        checkpoint()
        if (rs["role"]!=role or not is_digest(rs["pcm_f32le_sha256"]) or type(rs["full_stereo"]) is not bool
                or rs["summary"]["presence_probability"] is not None or rs["summary"]["true_snr_db"] is not None
                or (role!="mix" and not is_digest(rs["provenance"].get("wav_sha256")))):
            raise ValueError("source provenance")
        validate_table(rs["dynamics"],n,LEVEL_COLUMNS,HOP)
        validate_table(rs["stereo"],n,stereo_columns(rs["full_stereo"]),HOP)
        validate_table(rs["activity"],n,(("signal_evidence",1),("amplitude_attacks_trailing_1s",1)),HOP)
        guitar=rs.get("guitar_signature")
        if guitar is not None:
            if role not in GUITARS:raise ValueError("a non-guitar source cannot have a guitar descriptor")
            validate_table(guitar["data"],n,GUITAR_COLUMNS,GUITAR_HOP)
        elif role in GUITARS:
            raise ValueError("missing explicit guitar evidence")
        spans=rs["activity_spans"]
        if type(spans) is not list or len(spans)>n//(5*HOP)+1:raise ValueError("activity span count")
        previous=0
        for j,x in enumerate(spans):
            checkpoint_every(j)
            a,b,c,e=x["start_sample"],x["end_sample"],x["entry_confirmed_sample"],x["exit_confirmed_sample"]
            if (any(type(z) is not int for z in (a,b,c)) or not previous<=a<c<=b<=n
                    or (e is not None and (type(e) is not int or not b<e<=n))
                    or type(x["eof"]) is not bool or x["eof"]!=(e is None)
                    or (x["eof"] and b!=n)):
                raise ValueError("activity timestamp")
            previous=b
    g=[k for k in GUITARS if k in body["sources"]]
    if (body["guitar"]["sources"]!=g or body["guitar"]["presence_probability"] is not None
            or body["guitar"]["status"]!=("separate-source-evidence" if g else "unknown")):
        raise ValueError("unsupported guitar identity")
    pitch=body["pitch"]
    if "data" in pitch:
        if ("vocals" not in body["sources"] or pitch["status"] not in ("supported","sparse","unknown")
                or pitch["stats"]["status"]!=pitch["status"]
                or (pitch["status"]!="supported" and (pitch["stats"]["median_hz"] is not None
                    or pitch["stats"]["range_p10_p90_hz"] is not None))):
            raise ValueError("pitch must have an exact supplied vocal stem and matching evidence status")
        validate_table(pitch["data"],n,PITCH_COLUMNS,PITCH_BIN)
    elif pitch["status"]!="unknown":raise ValueError("missing pitch is unknown")
    raw=body["rhythm"]["raw_activations"]
    if raw is not None:
        if type(raw) is not list or len(raw)>2:raise ValueError("raw activation count")
        for view in raw:validate_table(view["table"],n,tuple((c,1) for c in DRUMS),RATE//100,floating=True)
    return body


def destination(variant,uid):
    if type(variant) is not str or VARIANT.fullmatch(variant) is None:raise ValueError("invalid analysis variant")
    p=STORE if variant=="default" else STORE/variant
    if p.resolve()!=p:raise ValueError("analysis output directory is a symlink")
    return p/(uid+".json.z")


def publish(body,song):
    if body["extractor"]!=EXTRACTOR:raise ValueError("prior extractor results remain read-only")
    validate(body,song,body["variant"])
    dest=destination(body["variant"],song.uid);parent=dest.parent
    parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    raw=json.dumps(body,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    payload=zlib.compress(raw,4)
    if len(raw)>MAX_RAW or len(payload)>MAX_PACKED:raise ValueError("primary sidecar exceeds local budget")
    fd,name=tempfile.mkstemp(prefix=".candidate-",dir=parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(payload);f.flush();os.fsync(f.fileno())
        try:os.link(name,dest,follow_symlinks=False)
        except FileExistsError:
            old=read_json_file(dest,MAX_PACKED,compressed=True,raw_limit=MAX_RAW)
            # Timings are measurements, not part of content reproducibility.
            if {k:v for k,v in old.items() if k!="timings"}!={k:v for k,v in body.items() if k!="timings"}:
                raise FileExistsError(errno.EEXIST,"different immutable result already exists; choose another --variant") from None
        os.unlink(name);name=None
        dfd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(dfd)
        finally:os.close(dfd)
    finally:
        if name is not None:os.unlink(name)
    return dest


def read_result(track,variant):
    song=locate(recording_name(track))
    dest=destination(variant,song.uid)
    try:body=read_json_file(dest,MAX_PACKED,compressed=True,raw_limit=MAX_RAW)
    except FileNotFoundError:return "missing",None
    body=validate(body,song,variant)
    try:
        if (fingerprints(song)!=body["identity"]["maps"] or not song.audio
                or stamp(song.audio.resolve(strict=True),2*1024**3)!=body["identity"]["original_audio"]):
            return "stale",None
    except (OSError,ValueError):return "stale",None
    return "ready",body


def public_pitch(pitch,extractor):
    value={k:v for k,v in pitch.items() if k!="data"}
    if extractor in LEGACY_EXTRACTORS and value["status"]=="supported":
        # Old sidecars remain immutable/readable; don't present one-bin
        # legacy logic as current support for a whole-song F0 summary.
        value.update(status="legacy-any-bin",reason="legacy raw bins only; re-extract as a new variant",
                     stats=value["stats"]|dict(status="legacy-any-bin",median_hz=None,
                       range_p10_p90_hz=None,median_voiced_probability=None,trend="unknown"))
    return value


def summary(body):
    s=body["sources"]
    return dict(status="ready",track=body["track"],uid=body["uid"],variant=body["variant"],extractor=body["extractor"],
                frames=body["timebase"]["frames"],seconds=body["timebase"]["frames"]/RATE,
                alignment=body["alignment"],mix=s["mix"]["summary"],
                stems={k:v["summary"]|{"entries":len(v["activity_spans"]),"model":v["provenance"]["model"]}
                           |({"guitar_recurrences":len(v["guitar_signature"]["recurrence"]),
                              "guitar_upper_register_clues":len(v["guitar_signature"]["upper_register"])}
                              if "guitar_signature" in v else {})
                       for k,v in s.items() if k!="mix"},
                pitch=public_pitch(body["pitch"],body["extractor"]),guitar=body["guitar"],
                rhythm=dict(degenerate_sections=body["rhythm"]["degenerate_sections"],
                            agreement={k:{z:v[z] for z in ("mix_count","drums_count","agreed_count")}
                                       for k,v in body["rhythm"]["percussion"].items()}),
                seconds_by_stage=body["timings"])


def self_test():
    import numpy as np
    t=np.arange(2*RATE,dtype=np.float64)/RATE
    x=.2*np.sin(math.tau*220*t)
    stereo=np.column_stack((x,x)).astype("<f4")
    read=lambda a,n:stereo[a:a+n]
    result=analyze_source(read,len(stereo))
    assert result.public["summary"]["stereo_kind"]=="near-dual-mono"
    level=unpack_table(result.public["dynamics"],len(x),LEVEL_COLUMNS,HOP)
    assert abs(float(np.nanmedian(level[:,0]))+16.99)<.2
    pitch=analyze_pitch(read,len(x),result.power,result.power)
    assert pitch["stats"]["status"]=="supported"
    hz=pitch["stats"]["median_hz"]
    assert abs(1200*math.log2(hz/220))<50
    zero=lambda a,n:np.zeros((n,2),dtype="<f4")
    quiet=analyze_source(zero,RATE,role="vocals",mix_power=np.zeros(RATE//HOP))
    assert quiet.public["summary"]["observed_frames"]["quiet"]==RATE//HOP
    assert analyze_pitch(zero,RATE,quiet.power,quiet.power)["stats"]["status"]=="unknown"
    print(json.dumps(dict(status="ok",dual_mono=True,known_220_hz=hz,silence_pitch="unknown"),ensure_ascii=False))


def main(argv=None):
    p=ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="task",required=True)
    sub.add_parser("self-test",help="synthetic DSP only; no music audio or sidecars")
    rd=sub.add_parser("read",help="read-only status/summary; never opens PCM")
    rd.add_argument("track");rd.add_argument("--variant",default="default")
    an=sub.add_parser("analyze",help="one exact recording, no batch")
    an.add_argument("track");an.add_argument("--mix");an.add_argument("--variant",default="default")
    an.add_argument("--stem-dir");an.add_argument("--manifest")
    an.add_argument("--model");an.add_argument("--model-version");an.add_argument("--weights-sha256")
    an.add_argument("--complete-partition",action="store_true")
    an.add_argument("--no-pitch",action="store_true");an.add_argument("--activations")
    a=p.parse_args(argv)
    try:
        isolated()
        if a.task=="read":
            status,data=read_result(a.track,a.variant)
            print(json.dumps(summary(data) if data is not None else {"status":status},ensure_ascii=False,allow_nan=False))
            return 0 if data is not None else 2
        if a.task=="analyze" and VARIANT.fullmatch(a.variant) is None:raise ValueError("invalid variant slug")
        local_scope();isolated(writing=True);cpu_config()
        if a.task=="self-test":self_test();return 0
        with os.fdopen(os.open(WORK/".active.lock",os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600),"wb") as lock:
            if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):raise ValueError("invalid analysis lock")
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            b,song=analyze_song(a)
            target=publish(b,song)
            print(json.dumps(summary(b)|{"stored_bytes":target.stat().st_size},ensure_ascii=False,allow_nan=False))
        return 0
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,ArithmeticError,
            subprocess.SubprocessError,zlib.error,ImportError) as exc:
        print("Primary analysis stopped:",exc,file=sys.stderr)
        return 1


if __name__=="__main__":raise SystemExit(main())
