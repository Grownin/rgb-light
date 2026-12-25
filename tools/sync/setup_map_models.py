#!/usr/bin/env python3
"""Explicit model-file setup; --check is offline, --download only fetches pinned weights."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import json,os,tempfile
from urllib.request import urlopen
from map_models import DEMUCS4,DEMUCS6,FOLDS,digest
from profile_paths import DATA_HOME

DEMUCS_BASE="https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/"
AIO_BASE="https://huggingface.co/taejunkim/allinone/resolve/c21acf7d850e75ec978fbcc04f70da3b06d96139/"
LIMIT=256*1024**2

def canonical(path):
    p=Path(path).expanduser().absolute()
    if p.resolve()!=p:raise ValueError("noncanonical model directory, symlinks are not allowed")
    return p

def manifest(root,stage):
    root=canonical(root)
    items=[]
    if stage in ("c","all"):
        items.append((root/"demucs"/DEMUCS4[0],DEMUCS_BASE+DEMUCS4[0],DEMUCS4[1]))
        items.extend((root/"aio"/name,AIO_BASE+name,h) for name,h in FOLDS.items())
    if stage in ("6s","all"):
        items.append((root/"demucs"/DEMUCS6[0],DEMUCS_BASE+DEMUCS6[0],DEMUCS6[1]))
    return items

def check(path,expected):
    if not path.exists() and not path.is_symlink():return "missing"
    try:return "ready" if digest(path)==expected else "invalid"
    except (OSError,ValueError):return "invalid"

def install(path,url,expected,opener=urlopen):
    path=canonical(path)
    status=check(path,expected)
    if status=="ready":return "already-verified"
    if status!="missing":raise ValueError(f"Existing model conflicts; not overwritten: {path.name}")
    if not url.startswith("https://"):raise ValueError("HTTPS model source required")
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.parent.resolve()!=path.parent:raise ValueError("unsafe model destination")
    tmp=None
    try:
        h=sha256();size=0
        with opener(url,timeout=60) as response, tempfile.NamedTemporaryFile(mode="wb",dir=path.parent,prefix=".model-",delete=False) as out:
            tmp=Path(out.name)
            if not response.geturl().startswith("https://"):raise ValueError("refusing a non-HTTPS redirect")
            while chunk:=response.read(1024*1024):
                size+=len(chunk)
                if size>LIMIT:raise ValueError("model download exceeds bounded size")
                h.update(chunk);out.write(chunk)
            if not size or h.hexdigest()!=expected:raise ValueError("SHA-256 mismatch; no model installed")
            out.flush();os.fsync(out.fileno())
        try:os.link(tmp,path,follow_symlinks=False)
        except FileExistsError:
            if check(path,expected)!="ready":raise ValueError("destination changed; not overwritten")
        return "verified"
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)

def main(argv=None):
    p=ArgumentParser(description=__doc__)
    op=p.add_mutually_exclusive_group(required=True);op.add_argument("--check",action="store_true");op.add_argument("--download",action="store_true")
    p.add_argument("--root",type=Path,default=DATA_HOME/"models");p.add_argument("--stage",choices=("c","6s","all"),default="all")
    args=p.parse_args(argv);failed=0
    for path,url,h in manifest(args.root,args.stage):
        try: status=check(path,h) if args.check else install(path,url,h)
        except (OSError,ValueError) as exc:status="error: "+str(exc);failed+=1
        else:
            if status not in ("ready","verified","already-verified"):failed+=1
        print(json.dumps({"file":path.name,"status":status}),flush=True)
    print("Demucs directory:",canonical(args.root)/"demucs")
    print("All-In-One directory:",canonical(args.root)/"aio")
    print("ADTOF model is bundled in its separately installed package; map_generate.py --check verifies it.")
    return 2 if failed else 0
if __name__=="__main__":raise SystemExit(main())
