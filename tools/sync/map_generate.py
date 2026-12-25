#!/usr/bin/env python3
"""Explicit bounded preparation of local tracks. --check is read-only, --run opt-in."""
from argparse import ArgumentParser
from array import array
from contextlib import contextmanager
from pathlib import Path
from hashlib import sha256
import fcntl,json,math,os,shutil,stat,subprocess,sys,tempfile,zlib
from threading import Timer
from profile_paths import DATA_HOME,LIBRARY_ROOT
from map_io_0216 import read_json,load as read_map,validate_b,samples,UID
import map_models
MAX_FILES=10000;MAX_S=1200;MAX_BYTES=2*1024**3;CAT_MAX=2*1024**2
AUDIO={".flac",".mp3",".opus",".ape"}

def canonical(p,*,exists=True):
    p=Path(p).expanduser().absolute()
    if p.resolve(strict=exists)!=p:raise ValueError("symlink/noncanonical path")
    return p
def source_stamp(p):
    st=p.lstat()
    if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=MAX_BYTES:raise ValueError("invalid source file")
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
def inputs(paths,library):
    if library is None:raise ValueError("set RGB_LIGHT_LIBRARY_ROOT to an absolute music directory")
    library=canonical(library)
    if not library.is_dir():raise ValueError("library directory missing")
    seen=set();out=[]
    def add(p):
        if p.suffix.casefold() not in AUDIO:return
        p=canonical(p)
        if not p.is_relative_to(library):raise ValueError("source outside configured library")
        source_stamp(p)
        if p not in seen:
            seen.add(p);out.append(p)
            if len(out)>MAX_FILES:raise ValueError("selection exceeds 10000 sources")
    for x in paths:
        p=canonical(x)
        if not p.is_relative_to(library):raise ValueError("selection outside configured library")
        if p.is_dir():
            def fail(e):raise e
            for directory,dirs,files in os.walk(p,onerror=fail,followlinks=False):
                dirs[:]=sorted(d for d in dirs if not (Path(directory)/d).is_symlink())
                for f in sorted(files):
                    q=Path(directory)/f
                    if not q.is_symlink():add(q)
        elif p.is_file() and p.suffix.casefold() in AUDIO:add(p)
        else:raise ValueError("select a directory or FLAC/MP3/Opus/APE file")
    return tuple(sorted(out))
def catalog(root):
    p=root/"pilot/catalog.json"
    if not p.exists():
        if p.is_symlink():raise ValueError("catalog symlink")
        return {}
    c=read_json(p,CAT_MAX)
    if type(c) is not dict or any(type(k) is not str or type(v) is not dict or not isinstance(v.get("id"),str) or not UID.fullmatch(v["id"]) for k,v in c.items()):
        raise ValueError("invalid catalog")
    return c
def paths(root,uid):
    samples(uid)
    return {"b":root/"pilot"/(uid+".rgbz"),"c":root/"neural/maps"/(uid+".json.z"),"light":root/"neural/stems"/uid/"light.z"}
def validate_map_file(path,uid,kind):
    from pilot_analyze import VERSION
    from neural_map import validate
    m=read_map(path,uid,kind)
    if kind=="b":validate_b(m,uid,VERSION)
    elif kind=="c":validate(m,uid,samples(uid)/8000)
    else:
        if (m.get("id")!=uid or m.get("version")!=1 or type(m.get("frames")) is not list or len(m["frames"])!=(samples(uid)+159)//160
            or any(type(r) is not list or len(r)!=7 or any(type(x) is not int or not 0<=x<=255 for x in r) for r in m["frames"])):raise ValueError("invalid light map")
    return m
def state(root,uid):
    out={}
    for k,p in paths(root,uid).items():
        if not p.exists() and not p.is_symlink():out[k]="missing";continue
        try:validate_map_file(p,uid,k);out[k]="ready"
        except (OSError,ValueError,KeyError,TypeError,AttributeError,zlib.error):out[k]="invalid"
    if out["b"]!="ready" and (out["c"]=="ready" or out["light"]=="ready"):out["b"]="invalid"
    return out
def probe(path):
    argv=["ffprobe","-v","error","-protocol_whitelist","file","-select_streams","a:0",
          "-show_entries","stream=codec_name,sample_rate,channels,duration:format=duration:format_tags=artist,album_artist,title,album,genre","-of","json",str(path)]
    raw=subprocess.check_output(argv,timeout=30)
    if len(raw)>65536:raise ValueError("oversized audio metadata")
    x=json.loads(raw);streams=x.get("streams",[])
    if len(streams)!=1:raise ValueError("audio stream unavailable")
    f=streams[0];rate=int(f["sample_rate"]);channels=int(f["channels"])
    if f.get("codec_name")!=path.suffix.casefold()[1:]:raise ValueError("audio codec does not match supported extension")
    duration=float(f.get("duration") or x["format"]["duration"])
    if not math.isfinite(duration) or not .5<=duration<=MAX_S or not 8000<=rate<=192000 or not 1<=channels<=2:
        raise ValueError("unsupported ordinary record (0.5–1200 s, mono/stereo, 8–192 kHz); long path separate")
    tags={}
    for k,v in x.get("format",{}).get("tags",{}).items():
        k=k.casefold()
        if k in ("artist","album_artist","title","album","genre") and isinstance(v,str):
            tags[k]=" ".join(v.split())[:160]
    return tags,dict(rate=rate,channels=channels,duration=duration,codec=f["codec_name"])
@contextmanager
def decoder(argv,timeout=300):
    """Wall-clock watchdog also covers a blocked streaming read."""
    with subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as p:
        def kill():
            if p.poll() is None:p.kill()
        timer=Timer(timeout,kill);timer.daemon=True;timer.start()
        try:yield p
        finally:
            timer.cancel()
            if p.poll() is None:p.kill()
            p.wait()

def decode(path,info):
    """Same native s32le hash + mono8k count; bounded output, no proxy."""
    from primary_analysis_cli import ff
    h=sha256();size=0;cap=info["rate"]*info["channels"]*4*(MAX_S+1)
    with decoder(ff(path)+["-f","s32le","-"]) as p:
        while b:=p.stdout.read(1024**2):
            size+=len(b)
            if size>cap:p.kill();raise ValueError("native PCM exceeds limit")
            h.update(b)
        if p.wait(timeout=20) or not size or size%(4*info["channels"]):raise ValueError("native decode incomplete")
    with decoder(ff(path)+["-ac","1","-ar","8000","-f","s16le","-"]) as p:
        raw=p.stdout.read(16000*(MAX_S+1))
        if len(raw)>=16000*(MAX_S+1):p.kill();raise ValueError("mono PCM exceeds limit")
        if p.wait(timeout=20) or not raw or len(raw)%2:raise ValueError("mono decode incomplete")
    n=len(raw)//2
    if not 4000<=n<=MAX_S*8000 or abs(size/(4*info["channels"]*info["rate"])-n/8000)>.005:raise ValueError("native vs mono clock")
    pcm=array("h",raw)
    if sys.byteorder!="little":pcm.byteswap()
    return h.hexdigest()+"-"+str(n),pcm
def name_for(c,uid,path,tags):
    rows=[(k,v) for k,v in c.items() if v["id"]==uid]
    if len(rows)>1:raise ValueError("ambiguous existing UID rows")
    if rows:
        name,row=rows[0]
        if row.get("path")!=str(path):raise ValueError("duplicate recording at another path; existing binding preserved")
        return name,row
    if any(v.get("path")==str(path) for v in c.values()):raise ValueError("recording identity changed at existing path; no silent rebind")
    artist=(tags.get("artist") or tags.get("album_artist") or path.parent.name or "Unknown")[:200]
    title=(tags.get("title") or path.stem)[:200]
    name=" ".join((artist+" — "+title).split())
    if not name or not name.isprintable() or name.startswith("C · AI · "):raise ValueError("invalid display name")
    if name in c:name+=" · "+uid
    if name in c:raise ValueError("catalog name conflict")
    return name,dict(id=uid,path=str(path),tags=tags)
def sync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)
def atomic_catalog(path,rows):
    data=json.dumps(rows,ensure_ascii=False,allow_nan=False,indent=2).encode()
    if len(data)>CAT_MAX:raise ValueError("catalog exceeds runtime bound")
    fd,tmp=tempfile.mkstemp(prefix=".catalog-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path);tmp=None;sync_dir(path.parent)
    finally:
        if tmp:os.unlink(tmp)
def publish(path,dest):
    """Never replace a map. Stage and destination are same profile/filesystem."""
    if dest.parent.resolve()!=dest.parent:raise ValueError("unsafe output path")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with path.open("rb") as f:os.fsync(f.fileno())
    os.link(path,dest,follow_symlinks=False)
    sync_dir(dest.parent)
@contextmanager
def lock(path):
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):raise ValueError("unsafe lock")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:os.close(fd)
def safe_profile(root,library):
    root=canonical(root,exists=False)
    if library is None:raise ValueError("library required")
    library=canonical(library)
    if root.is_relative_to(library) or library.is_relative_to(root):raise ValueError("profile and library must be separate")
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    for folder in (root/"pilot",root/"neural",root/"map-analysis-work"):
        if folder.resolve()!=folder:raise ValueError("unsafe profile subdirectory")
        folder.mkdir(mode=0o700,exist_ok=True)
    return root
def worker(stage,path,uid,name,row,info,kind,args):
    # Worker uses a dedicated disposable DATA_HOME; all legacy writers point
    # there. Inputs + selected model paths are read-only. No default cache writes.
    need=int(info["duration"]*44100*2*4*(8 if kind=="6s" else 5))+512*1024**2
    if shutil.disk_usage(stage).free<need+1024**3:raise ValueError("insufficient disk space for isolated model staging")
    req={"stage":str(stage),"source":str(path),"uid":uid,"name":name,"row":row,"info":info,
         "kind":kind,"device":args.device,"demucs":str(args.demucs_dir) if args.demucs_dir else None,
         "aio":str(args.aio_dir) if args.aio_dir else None}
    (stage/"worker.json").write_text(json.dumps(req,ensure_ascii=False))
    env=os.environ.copy();env.update(RGB_LIGHT_DATA_DIR=str(stage),PYTHONDONTWRITEBYTECODE="1",
        HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
        TMPDIR=str(stage),XDG_CACHE_HOME=str(stage/"cache"),TORCH_HOME=str(stage/"torch"),
        NUMBA_CACHE_DIR=str(stage/"cache"/"numba"),MPLCONFIGDIR=str(stage/"cache"),ADTOF_USE_KERAS_GRU="0")
    subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("map_worker.py")),str(stage/"worker.json")],env=env,check=True,timeout=4*3600)
def primary_status(root,name,uid,row):
    from instrument_lab import Song
    from primary_analysis_cli import validate,VARIANT,MAX_PACKED,MAX_RAW,stamp
    from instrument_lab import fingerprints
    from primary_analysis import EXTRACTOR
    d=root/"primary-analysis-v1"/"htdemucs6-r1"/(uid+".json.z")
    if not d.exists() and not d.is_symlink():return "missing"
    try:
        v=read_json(d,MAX_PACKED,compressed=True,raw_limit=MAX_RAW)
        p=paths(root,uid);song=Song(name,uid,round(samples(uid)/8),p["b"],p["c"],p["light"],Path(row["path"]))
        validate(v,song,"htdemucs6-r1")
        if v["extractor"]!=EXTRACTOR or v["alignment"]["status"]!="supported" or v["identity"]["maps"]!=fingerprints(song) or v["identity"]["original_audio"]!=stamp(song.audio,MAX_BYTES):return "invalid"
        roles={"vocals","bass","drums","other","guitar","piano"}
        if set(v["sources"])!=roles|{"mix"} or any(v["sources"][r]["provenance"].get("weights_sha256")!=map_models.DEMUCS6[1] or v["sources"][r]["provenance"].get("model")!="6s" or v["sources"][r]["provenance"].get("version")!="demucs-infer "+map_models.VERSIONS["demucs-infer"] for r in roles):return "invalid"
        raw=v["rhythm"]["raw_activations"]
        if type(raw) is not list or len(raw)!=2 or {r["source"] for r in raw}!={"mix","drums"} or any(r["weights_sha256"]!=map_models.ADTOF_SHA or r.get("version")!="adtof-pytorch "+map_models.VERSIONS["adtof-pytorch"] or r.get("missing_keys")!=[] or r.get("unexpected_keys")!=[] for r in raw):return "invalid"
        return "ready"
    except (OSError,ValueError,KeyError,TypeError,AttributeError,zlib.error):return "invalid"
def prepare_one(root,path,args):
    before=source_stamp(path)
    tags,info=probe(path);uid,pcm=decode(path,info)
    if before!=source_stamp(path):raise ValueError("source changed during identity decode")
    c=catalog(root);name,row=name_for(c,uid,path,tags)
    states=state(root,uid)
    if "invalid" in states.values():raise ValueError("existing map invalid/conflicting; original untouched")
    wants_c=args.stage in ("c","all")
    wants_6=args.stage in ("6s","all")
    if wants_6 and not wants_c and states!={"b":"ready","c":"ready","light":"ready"}:
        raise ValueError("6s additive requires existing validated B+C+light")
    if wants_c and (states["c"]=="ready") != (states["light"]=="ready"):
        # A killed previous publish may leave one valid file. Never overwrite
        # it or mix distinct model runs: explicit repair required.
        raise ValueError("incomplete pre-existing C/light pair; preserved, manual repair needed")
    desired=("b","light","c") if wants_c else ("b",)
    if (wants_c or args.stage=="b") and all(states[k]=="ready" for k in desired):
        del pcm
        if name not in c:
            with lock(root/"pilot/catalog.lock"):
                latest=catalog(root);n,r=name_for(latest,uid,path,tags)
                if n!=name or r!=row or state(root,uid)!=states or source_stamp(path)!=before:
                    raise ValueError("source/catalog/maps changed")
                if name not in latest:latest[name]=row;atomic_catalog(root/"pilot/catalog.json",latest)
    elif wants_c or args.stage=="b":
        with tempfile.TemporaryDirectory(prefix="track-",dir=root/"map-analysis-work") as tmp:
            stage=Path(tmp);(stage/"pilot").mkdir();(stage/"neural").mkdir()
            sp=paths(stage,uid);rp=paths(root,uid)
            if states["b"]=="missing":
                from pilot_analyze import analyze
                b=analyze(pcm);b["id"]=uid
                sp["b"].write_bytes(zlib.compress(json.dumps(b,allow_nan=False,separators=(",",":")).encode()))
                validate_map_file(sp["b"],uid,"b")
            else:shutil.copyfile(rp["b"],sp["b"])
            del pcm
            atomic_catalog(stage/"pilot/catalog.json",{name:row})
            if wants_c and states["c"]=="missing":
                worker(stage,path,uid,name,row,info,"c",args)
                validate_map_file(sp["c"],uid,"c");validate_map_file(sp["light"],uid,"light")
            if before!=source_stamp(path):raise ValueError("source changed; cannot publish")
            with lock(root/"pilot/catalog.lock"):
                latest=catalog(root);n,r=name_for(latest,uid,path,tags)
                if n!=name or r!=row or before!=source_stamp(path):raise ValueError("source/catalog changed")
                latest_states=state(root,uid)
                if latest_states!=states:raise ValueError("map state changed; retry")
                if name not in latest and len(json.dumps({**latest,name:row},ensure_ascii=False,allow_nan=False,indent=2).encode())>CAT_MAX:
                    raise ValueError("catalog exceeds runtime bound")
                for k in desired:
                    if states[k]=="missing":publish(sp[k],rp[k])
                if name not in latest:latest[name]=row;atomic_catalog(root/"pilot/catalog.json",latest)
    else:del pcm
    if wants_6:
        old=primary_status(root,name,uid,row)
        if old=="invalid":raise ValueError("invalid/stale existing 6s; not overwritten")
        if old=="missing":
            with tempfile.TemporaryDirectory(prefix="track6-",dir=root/"map-analysis-work") as tmp:
                stage=Path(tmp);sp=paths(stage,uid)
                for k,p in paths(root,uid).items():sp[k].parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,sp[k])
                atomic_catalog(stage/"pilot/catalog.json",{name:row})
                worker(stage,path,uid,name,row,info,"6s",args)
                if primary_status(stage,name,uid,row)!="ready":raise ValueError("6s sidecar did not pass exact validation")
                if before!=source_stamp(path):raise ValueError("source changed; 6s not published")
                with lock(root/"pilot/catalog.lock"):
                    if source_stamp(path)!=before or catalog(root).get(name)!=row or any(map_models.digest(p,64*1024**2)!=map_models.digest(sp[k],64*1024**2) for k,p in paths(root,uid).items()):
                        raise ValueError("C/catalog changed during 6s")
                    if primary_status(root,name,uid,row)!="missing":raise ValueError("6s state changed")
                    dest=root/"primary-analysis-v1/htdemucs6-r1"/(uid+".json.z")
                    publish(stage/"primary-analysis-v1/htdemucs6-r1"/dest.name,dest)
    return name,uid
def main(argv=None):
    p=ArgumentParser(description=__doc__)
    p.add_argument("paths",nargs="+")
    action=p.add_mutually_exclusive_group(required=True);action.add_argument("--check",action="store_true");action.add_argument("--run",action="store_true")
    p.add_argument("--stage",choices=("b","c","6s","all"),default="all")
    p.add_argument("--device",choices=("cpu","cuda","auto"),default="auto")
    p.add_argument("--demucs-dir",type=lambda p:canonical(p));p.add_argument("--aio-dir",type=lambda p:canonical(p))
    args=p.parse_args(argv)
    files=inputs(args.paths,LIBRARY_ROOT)
    stages={"b","c","6s"} if args.stage=="all" else {args.stage}
    pre=map_models.preflight(stages,args.demucs_dir,args.aio_dir)
    pre["stage"]=args.stage;pre["files"]=len(files)
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pre["ready"]=False;pre["missing"].append("ffmpeg/ffprobe")
    print(json.dumps(pre,ensure_ascii=False),flush=True)
    if args.check:
        canonical(DATA_HOME,exists=False)
        cat=catalog(DATA_HOME)
        for f in files:
            rows=[(k,v) for k,v in cat.items() if v.get("path")==str(f)]
            known=None;sidecar=None
            if len(rows)==1:
                name,row=rows[0];known=state(DATA_HOME,row["id"])
                if known=={"b":"ready","c":"ready","light":"ready"}:
                    sidecar=primary_status(DATA_HOME,name,row["id"],row)
            print(json.dumps({"path":str(f),"status":"planned","known_map":known,"known_6s":sidecar,
                              "note":"identity decode only on --run"},ensure_ascii=False))
        return 0 if files and pre["ready"] else 2
    if not files or not pre["ready"]:return 2
    root=safe_profile(DATA_HOME,LIBRARY_ROOT);fail=0
    with lock(root/"map-analysis.lock"):
        for f in files:
            try:
                name,uid=prepare_one(root,f,args)
                print(json.dumps(dict(path=str(f),name=name,uid=uid,status="ready"),ensure_ascii=False),flush=True)
            except Exception as exc:
                fail+=1;print(json.dumps(dict(path=str(f),status="error",reason=str(exc)[:300]),ensure_ascii=False),flush=True)
    return int(bool(fail))
if __name__=="__main__":raise SystemExit(main())
