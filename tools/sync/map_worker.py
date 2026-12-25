"""Private subprocess for one explicit local model step; no remote downloads."""
import json,os,sys,stat,subprocess,shutil
from pathlib import Path
from argparse import Namespace
from contextlib import closing
import map_models as models
from profile_paths import DATA_HOME,LIBRARY_ROOT
from map_generate import source_stamp,MAX_BYTES,MAX_S,canonical,decode,paths,decoder

def scope(stage):
    # Isolated child only: reject networking and all writes outside the
    # disposable profile; legacy analyzer may perform multiple local writes.
    def check(value,fd=None):
        if isinstance(value,int):
            p=Path(os.readlink(f"/proc/self/fd/{value}"))
        else:
            p=Path(os.fsdecode(value))
            if not p.is_absolute() and isinstance(fd,int) and fd>=0:p=Path(os.readlink(f"/proc/self/fd/{fd}"))/p
        p=p.resolve()
        if p==Path("/dev/null"):return
        if not p.is_relative_to(stage):raise PermissionError("analysis worker cannot write outside its temporary profile")
    def audit(event,args):
        if event.startswith(("socket.","urllib.")):raise PermissionError("analysis worker is offline; install/cache models explicitly first")
        if event=="subprocess.Popen":
            exe,argv,*_=args
            exe=os.fspath(exe)
            if exe in ("/sbin/ldconfig","/usr/bin/ldconfig") and list(argv)==[exe,"-p"]:return
            if exe not in ("ffmpeg","ffprobe") or type(argv) not in (list,tuple):raise PermissionError("unexpected model subprocess")
            if list(argv)==["ffmpeg","-version"]:return
            if "-protocol_whitelist" not in argv or argv[argv.index("-protocol_whitelist")+1]!="file":
                raise PermissionError("analysis decoder must explicitly restrict to local files")
        elif event=="open" and type(args[2]) is int:
            if args[2]&(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND):check(args[0])
        elif event in ("os.mkdir","os.remove","os.rmdir","os.chmod","os.utime"):check(args[0],args[-1])
        elif event=="os.truncate":check(args[0])
        elif event in ("os.rename","os.link"):check(args[0],args[2]);check(args[1],args[3])
        elif event=="os.symlink":raise PermissionError("analysis worker does not create symlinks")
    sys.addaudithook(audit)

def device_for(wanted,torch):
    if wanted=="auto":wanted="cuda" if torch.cuda.is_available() else "cpu"
    if wanted=="cuda" and not torch.cuda.is_available():raise RuntimeError("CUDA unavailable")
    return wanted

def run_c(req,stage,source,targets):
    import torch
    import allin1_infer.stems as stems
    from demucs_infer.checkpoint_runtime import CheckpointRuntime
    import neural_analyze as na
    device=device_for(req["device"],torch)
    # Exact registered four-stem model, but explicit staged cache instead of
    # package default global cache. Original All-In-One pipeline unchanged.
    original=stems.get_model
    def local_model(name):
        if name!="htdemucs":raise ValueError("unexpected C stem model")
        return CheckpointRuntime(name,cache_dir=targets["demucs4"].parent).load_registered_model()
    stems.get_model=local_model
    try:
        hub=stage/"torch"/"hub";cache=hub/"checkpoints";cache.mkdir(parents=True)
        for n in models.FOLDS:
            shutil.copyfile(targets[n],cache/n)
        torch.hub.set_dir(str(hub))
        # ADTOF package path verified before and after. Its loader reads the
        # installed weights, not the copy, and cannot write out of stage.
        na.process(req["name"],source,Namespace(check=False,force=False,device=device,maps_only=False),req["uid"])
    finally:stems.get_model=original

def adtof_features(path,frames,processor,cli,np):
    with closing(cli.PCM(path,frames)) as source:
        mono=source(0,frames).mean(axis=1,dtype=np.float32);source.verify()
    spec=processor.compute_stft(mono)
    feat=processor.apply_filterbank(spec).T.astype(np.float32,copy=False)
    if feat.shape!=(frames//441+1,processor.get_n_bins()) or not np.isfinite(feat).all():raise ValueError("ADTOF feature clock")
    return feat[None,:,:,None]

def verified_original(path,uid,info,cli):
    # Legacy exact_flac identity restriction excludes compressed containers
    # and mono. The same native SHA/mono8k clock is verified independently.
    if path.suffix.lower()==".flac" and info["channels"]==2:return cli.exact_flac(path,uid)
    before=cli.stamp(path,MAX_BYTES)
    actual,pcm=decode(path,info);del pcm
    if actual!=uid or cli.stamp(path,MAX_BYTES)!=before:raise ValueError("generic source identity changed")
    # Native frame count from codec clock: stream/decode exact count rather
    # than trusting metadata duration or flooring a resampled signal.
    total=0
    with decoder(cli.ff(path)+["-f","s32le","-"]) as p:
        while b:=p.stdout.read(512*1024):
            total+=len(b)
            if total>info["rate"]*info["channels"]*4*(MAX_S+1):p.kill();raise ValueError("native bound")
        if p.wait(timeout=15) or not total or total%(4*info["channels"]):raise ValueError("native clock")
    if cli.stamp(path,MAX_BYTES)!=before:raise ValueError("source changed")
    return before,{"rate":info["rate"],"frames":total//(4*info["channels"]),"channels":info["channels"],
                   "subtype":info["codec"],"container":path.suffix[1:].casefold(),
                   "identity_basis":"native decoded original; no proxy"}

def run_6s(req,stage,source,targets):
    import random,numpy as np,soundfile as sf,torch
    import adtof_pytorch as ad
    from adtof_pytorch.audio import create_adtof_processor
    from demucs_infer.pretrained import get_model
    from demucs_infer.apply import apply_model
    import primary_analysis_cli as cli
    from primary_analysis import DRUMS,RATE
    from instrument_lab import locate_primary
    uid=req["uid"];info=req["info"];device=device_for(req["device"],torch)
    folder=stage/"primary-work";folder.mkdir(exist_ok=True);work=folder/"stems";work.mkdir()
    before,_=verified_original(source,uid,info,cli)
    if tuple(ad.LABELS_5)!=(35,38,47,42,49):raise ValueError("ADTOF label mismatch")
    separator=get_model("5c90dfd2",repo=targets["demucs6"].parent).eval().to(device)
    stems=("drums","bass","other","vocals","guitar","piano")
    if set(separator.sources)!=set(stems):raise ValueError("wrong six stem model")
    model=ad.create_frame_rnn_model(ad.calculate_n_bins()).eval()
    pkg=torch.load(targets["adtof"],map_location="cpu",weights_only=True)
    weights=pkg.get("model_weights",pkg)
    missing,extra=model.load_state_dict(weights,strict=False)
    if missing or extra:raise ValueError("ADTOF state mismatch")
    model=model.to(device);processor=create_adtof_processor()
    raw=subprocess.check_output(cli.ff(source)+["-ar",str(RATE),"-ac","2","-f","f32le","-"],timeout=180,stderr=subprocess.DEVNULL)
    if len(raw)%8 or not 0<len(raw)<=RATE*MAX_S*8:raise ValueError("canonical decode bound")
    a=np.frombuffer(raw,dtype="<f4").reshape(-1,2).T.copy();del raw
    n=a.shape[1]
    if abs(n/RATE-int(uid.rsplit("-",1)[1])/8000)>.001 or not np.isfinite(a).all():raise ValueError("source clock/data")
    wav=torch.from_numpy(a);ref=wav.mean(0);mu=ref.mean();sd=ref.std()+1e-8
    random.seed(123);torch.manual_seed(123)
    with torch.inference_mode():
        out=apply_model(separator,((wav-mu)/sd)[None],shifts=1,split=True,overlap=.25,device=device,progress=False,num_workers=0)[0].cpu()*sd+mu
    written={}
    for role,v in zip(separator.sources,out):
        data=v.numpy()
        if data.shape!=a.shape or not np.isfinite(data).all():raise ValueError("stem shape/nonfinite")
        p=work/(role+".wav");sf.write(p,data.T,RATE,subtype="FLOAT");written[role]=p
    del out,v,data,wav,ref,mu,sd,separator
    mix=work/"mix.wav";sf.write(mix,a.T,RATE,subtype="PCM_24");del a
    streams=[];expected=(n+440)//441;used_device=device
    for role,p in (("mix",mix),("drums",written["drums"])):
        x=torch.from_numpy(adtof_features(p,n,processor,cli,np))
        try:
            with torch.inference_mode():pred=model(x.to(used_device)).cpu().numpy()[0]
        except RuntimeError as e:
            if used_device!="cuda" or "CUDNN_STATUS_NOT_SUPPORTED" not in str(e) or "out of memory" in str(e).lower():raise
            # Old runner's explicit full-sequence CPU fallback, no chunk/reset.
            used_device="cpu";model=model.to("cpu")
            with torch.inference_mode():pred=model(x).numpy()[0]
        if pred.shape==(expected+1,5) and n%441==0:pred=pred[:expected]
        if pred.shape!=(expected,5) or not np.isfinite(pred).all() or pred.min()<0 or pred.max()>1:raise ValueError("ADTOF output bound")
        label="source mix" if role=="mix" else "6s drum stem"
        streams.append(dict(source=role,rate=100,domain="probability",labels=list(DRUMS),
            model=f"ADTOF Frame-RNN ({label}; {used_device})",version="adtof-pytorch "+models.VERSIONS["adtof-pytorch"],
            weights_sha256=models.ADTOF_SHA,rows=pred[:,[0,1,3,2,4]].tolist(),missing_keys=[],unexpected_keys=[]))
        del x,pred
    (work/"manifest.json").write_text(json.dumps(dict(schema=1,uid=uid,complete_partition=True,stems=[
        dict(role=r,path=p.name,sha256=models.digest(p,cli.MAX_WAV),model="6s",version="demucs-infer "+models.VERSIONS["demucs-infer"],weights_sha256=models.DEMUCS6[1]) for r,p in written.items()])))
    (work/"adtof.json").write_text(json.dumps(dict(schema=1,uid=uid,streams=streams),allow_nan=False,separators=(",",":")))
    # Keep exact original validator, including source clock, map hashes,
    # closure/alignment and complete schema. Generic adapter scoped to this
    # single exact catalogue path, not a lossy proxy.
    old_exact,old_locate=cli.exact_flac,cli.locate
    cli.locate=locate_primary
    def exact(p,identity):
        if p!=source or identity!=uid:raise ValueError("unexpected primary source")
        return verified_original(p,identity,info,cli_generic)
    # Preserve the original FLAC function in proxy for generic wrapper.
    from types import SimpleNamespace
    cli_generic=SimpleNamespace(exact_flac=old_exact,stamp=cli.stamp,ff=cli.ff)
    cli.exact_flac=exact
    try:
        body,song=cli.analyze_song(Namespace(track=req["name"],mix=mix,stem_dir=None,manifest=work/"manifest.json",model=None,
             model_version=None,weights_sha256=None,complete_partition=False,no_pitch=False,activations=work/"adtof.json",variant="htdemucs6-r1"),workspace=work)
        if before!=cli.stamp(source,MAX_BYTES):raise ValueError("source changed during 6s")
        cli.publish(body,song)
    finally:cli.exact_flac,cli.locate=old_exact,old_locate

def main():
    path=canonical(sys.argv[1]);stage=canonical(DATA_HOME)
    if path.parent!=stage or path.name!="worker.json":raise ValueError("isolated work request required")
    req=json.loads(path.read_text());source=canonical(req["source"])
    if LIBRARY_ROOT is None or not source.is_relative_to(canonical(LIBRARY_ROOT)):raise ValueError("source outside configured library")
    if req["stage"]!=str(stage) or req["row"]["path"]!=str(source):raise ValueError("request identity mismatch")
    initial=source_stamp(source)
    stages={req["kind"]}
    pre=models.preflight(stages,req.get("demucs"),req.get("aio"))
    if not pre["ready"]:raise ValueError(str(pre["missing"]))
    scope(stage)
    targets=models.stage_models(stages,req.get("demucs"),req.get("aio"),stage)
    if req["kind"]=="c":run_c(req,stage,source,targets)
    elif req["kind"]=="6s":run_6s(req,stage,source,targets)
    else:raise ValueError("invalid model stage")
    if source_stamp(source)!=initial:raise ValueError("original source changed")
    from importlib.util import find_spec
    p=Path(find_spec("adtof_pytorch").origin).resolve().parent/"data/adtof_frame_rnn_pytorch_weights.pth"
    if models.digest(p)!=models.ADTOF_SHA:raise ValueError("ADTOF source weights changed")
if __name__=="__main__":main()
