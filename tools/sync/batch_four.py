import os,fcntl,json,time,shutil,traceback
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor,as_completed
from types import SimpleNamespace
from itertools import zip_longest
from pilot_forms import ROOT
from pilot_analyze import decode
from selected_album import add
from neural_map import HOME,filename
import stem_light

def selected_groups():
    import sys
    groups=sys.argv[1:]
    if not groups or any(Path(g).name!=g or g in (".","..") for g in groups):
        raise ValueError("Supply explicit artist folder names as arguments")
    return groups

def work(path):
    if (HOME/'STOP').exists() or shutil.disk_usage(HOME).free<8*2**30:
        return 'paused'
    try:
        uid,pcm=decode(path)
        del pcm
        with (HOME/('worker'+str(int(uid[:4],16)%16)+'.lock')).open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            print('START',path,'nice',os.nice(0),flush=True)
            add(path,SimpleNamespace(device='auto',force=False,check=False,maps_only=True))
            assert filename(uid).exists() and stem_light.load(uid)
            return 'ok'
    except Exception:
        traceback.print_exc()
        return 'error'

if __name__=='__main__':
    from profile_paths import LIBRARY_ROOT
    if LIBRARY_ROOT is None:raise RuntimeError('Set RGB_LIGHT_LIBRARY_ROOT')
    root=LIBRARY_ROOT.resolve(strict=True)
    groups=selected_groups()
    lists=[sorted(p for p in (root/g).rglob('*') if p.is_file() and p.suffix.lower()=='.flac' and not p.is_symlink()) for g in groups]
    paths=[p for row in zip_longest(*lists) for p in row if p]
    with (HOME/'analysis.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        print('TOTAL',len(paths),flush=True)
        with ProcessPoolExecutor(max_workers=2) as pool:
            jobs={pool.submit(work,p):p for p in paths}
            for i,f in enumerate(as_completed(jobs),1):
                print('RESULT',i,len(paths),f.result(),jobs[f],flush=True)
