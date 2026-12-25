"""Explicit artist/album selection. Never crawl the whole library."""
import argparse
import time
import fcntl
import json
from pathlib import Path
import subprocess
import zlib

import neural_analyze
import neural_map
from pilot_analyze import ROOT,VERSION,analyze,decode,atomic


def add(path,args):
    catalog=ROOT/'catalog.json'
    records=json.loads(catalog.read_text())
    uid,pcm=decode(path)
    name=next((n for n,r in records.items() if r['id']==uid),None)
    dest=ROOT/(uid+'.rgbz')
    valid=False
    if dest.exists():
        try:
            data=json.loads(zlib.decompress(dest.read_bytes()))
            valid=data['id']==uid and data['analyzer_version']==VERSION
            del data
        except (ValueError,KeyError,zlib.error):
            pass
    if not valid:
        data=analyze(pcm)
        data['id']=uid
        atomic(dest,zlib.compress(json.dumps(data,allow_nan=False,separators=(',',':')).encode()))
        del data
    del pcm
    with (ROOT/'catalog.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        records=json.loads(catalog.read_text())
        name=next((n for n,r in records.items() if r['id']==uid),None)
        if not name:
            tags=json.loads(subprocess.check_output(['ffprobe','-v','error','-protocol_whitelist','file',
            '-show_entries','format_tags=artist,album_artist,title,album,genre','-of','json',str(path)]))['format'].get('tags',{})
            tags={k.casefold():v for k,v in tags.items()}
            title=tags.get('title') or path.stem
            artist=tags.get('artist') or path.parent.parent.name
            name=f'{artist} — {title}'
            if name in records:
                name+=' · '+uid
            records[name]=dict(id=uid,path=str(path),tags=tags)
            atomic(catalog,json.dumps(records,ensure_ascii=False,indent=2).encode())
    neural_analyze.process(name,path,args,uid)
    return uid


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--check',action='store_true')
    parser.set_defaults(device='auto',force=False,maps_only=True)
    args=parser.parse_args()
    from profile_paths import LIBRARY_ROOT
    if LIBRARY_ROOT is None:parser.error('Сначала укажи RGB_LIGHT_LIBRARY_ROOT с абсолютной папкой библиотеки')
    root=LIBRARY_ROOT.resolve(strict=True)
    folder=args.folder.resolve(strict=True)
    if (folder!=root and root not in folder.parents) or not folder.is_dir():
        parser.error('Выбери папку исполнителя или альбома внутри настроенной библиотеки')
    paths=sorted(p for p in folder.rglob('*') if p.suffix.lower()=='.flac' and
                 p.is_file() and not p.is_symlink() and folder in p.resolve().parents)
    print(folder,'· FLAC',len(paths),flush=True)
    if not paths or args.check:
        return
    failures=0
    with (neural_map.HOME/'analysis.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for i,path in enumerate(paths,1):
            start=time.monotonic()
            print(f'[{i}/{len(paths)}]',path.name,flush=True)
            try:
                add(path,args)
                print(f"Весь трек · {time.monotonic()-start:.1f} с",flush=True)
            except Exception as exc:
                failures+=1
                print('Ошибка',path,exc,flush=True)
    print('Готово',len(paths)-failures,'Ошибок',failures)
    return int(bool(failures))


if __name__=='__main__':
    raise SystemExit(main())
