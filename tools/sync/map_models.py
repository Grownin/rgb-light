"""Explicit local model files and pinned analysis environment, no download."""
from pathlib import Path
from importlib import metadata,util
import hashlib,os,stat,shutil

VERSIONS={"demucs-infer":"4.4.0","all-in-one-infer":"3.1.0","adtof-pytorch":"0.1.0"}
PACKAGES=("numpy","scipy","soundfile","librosa","torch","demucs_infer","allin1_infer","adtof_pytorch")
DEMUCS4=("955717e8-8726e21a.th","8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4")
DEMUCS6=("5c90dfd2-34c22ccb.th","34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd")
ADTOF_SHA="1bc986e596ec47ba0b44916f87cd4a39f0b2bec23596df3fb5d0e87749217320"
FOLDS={
"harmonix-fold0-0vra4ys2.pth":"0db596dfb0995f41d62f6267d76a9d54c046f1649bd35e1dbeca0c5f9a7b8acd",
"harmonix-fold1-3ozjhtsj.pth":"607b4864eaabccd4f6951410d5ea6676666ad1cfa6ce2e18bc99f3824b77c3b7",
"harmonix-fold2-gmgo0nsy.pth":"67c28ec7ca612d365e5fcb152f6530eb53e34c4303940afb30fd17a295c958a4",
"harmonix-fold3-i92b7m8p.pth":"446d05672b2669cdb7d9b8bbbc228a4f3592484335a7995cca89a744e3950ddc",
"harmonix-fold4-1bql5qo0.pth":"96327222ab9b33c005388b788ba602f529aa03cc4dde1c859c011f1004490493",
"harmonix-fold5-x4z5zeef.pth":"c87f162a1090290bcbb863688746784919cf912c56744fb3d81a1a7dba3b114e",
"harmonix-fold6-x7t226rq.pth":"13e7e639bf30fcd3fa049ad863088773a4e57b06d7c68581385b3ef625c60688",
"harmonix-fold7-qwwskhg6.pth":"b888b7fba95efa3d5a37ca013fe7efe2741621ea9ca335e6b2723e4fd0fade57"}
def digest(path,limit=256*1024**2):
    path=Path(path)
    if not path.is_absolute() or path.resolve(strict=True)!=path:raise ValueError("noncanonical model file")
    st=path.lstat()
    if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:raise ValueError("model shape")
    h=hashlib.sha256()
    with path.open("rb") as f:
        while b:=f.read(1024**2):h.update(b)
    after=path.lstat()
    if (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns):
        raise ValueError("model changed")
    return h.hexdigest()
def files_for(stages,demucs_dir,aio_dir):
    out={}
    if "c" in stages:
        if demucs_dir is None or aio_dir is None:raise ValueError("C requires explicit --demucs-dir and --aio-dir")
        out["demucs4"]=(Path(demucs_dir)/DEMUCS4[0],DEMUCS4[1])
        out.update({n:(Path(aio_dir)/n,sha) for n,sha in FOLDS.items()})
    if "6s" in stages:
        if demucs_dir is None:raise ValueError("6s requires explicit --demucs-dir")
        out["demucs6"]=(Path(demucs_dir)/DEMUCS6[0],DEMUCS6[1])
    if stages&{"c","6s"}:
        spec=util.find_spec("adtof_pytorch")
        if spec is None or not spec.origin:raise ValueError("ADTOF not installed")
        out["adtof"]=(Path(spec.origin).resolve().parent/"data/adtof_frame_rnn_pytorch_weights.pth",ADTOF_SHA)
    return out
def preflight(stages,demucs_dir=None,aio_dir=None):
    miss=[];ok=[]
    if not stages&{"c","6s"}:return {"ready":True,"missing":[],"verified_models":[]}
    necessary=PACKAGES if "c" in stages else tuple(x for x in PACKAGES if x!="allin1_infer")
    for n in necessary:
        if util.find_spec(n) is None:miss.append("missing package "+n)
    for n,v in VERSIONS.items():
        if n=="all-in-one-infer" and "c" not in stages:continue
        try:
            if metadata.version(n)!=v:miss.append("wrong package version "+n+" (need "+v+")")
        except metadata.PackageNotFoundError:miss.append("missing package "+n)
    try:files=files_for(stages,demucs_dir,aio_dir)
    except (ValueError,OSError) as e:miss.append(str(e));files={}
    for n,(p,h) in files.items():
        try:
            if digest(p)!=h:raise ValueError("checksum mismatch")
            ok.append(n)
        except (ValueError,OSError) as e:miss.append(n+": "+str(e))
    return {"ready":not miss,"missing":miss,"verified_models":ok}
def stage_models(stages,demucs_dir,aio_dir,work):
    files=files_for(stages,demucs_dir,aio_dir)
    targets={}
    for n,(src,expected) in files.items():
        if digest(src)!=expected:raise ValueError("model changed: "+n)
        folder=work/("aio" if n in FOLDS else "models")
        folder.mkdir(exist_ok=True)
        dst=folder/src.name
        with src.open("rb") as a,dst.open("xb") as b:shutil.copyfileobj(a,b)
        if digest(dst)!=expected:raise ValueError("model copy mismatch")
        targets[n]=dst
    return targets
