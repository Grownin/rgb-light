"""Hand off the selected queue to the desktop CUDA session."""
import fcntl
import json
import analysis_index as cache
import os
import shutil
import time
import traceback
from itertools import zip_longest
from pathlib import Path
from types import SimpleNamespace

from neural_map import HOME

def selected_groups():
    import sys
    groups=sys.argv[1:]
    if not groups or any(Path(g).name!=g or g in (".","..") for g in groups):
        raise ValueError("Supply explicit artist folder names as arguments")
    return groups
from selected_album import add

def paths():
    from profile_paths import LIBRARY_ROOT
    if LIBRARY_ROOT is None:raise RuntimeError('Set RGB_LIGHT_LIBRARY_ROOT')
    root=LIBRARY_ROOT.resolve(strict=True)
    lists=[]
    for group in selected_groups():
        folder=root/group
        if not folder.is_dir():
            raise RuntimeError(f'Нет папки {folder}')
        lists.append(sorted(p for p in folder.rglob('*') if p.suffix.lower()=='.flac'
                            and p.is_file() and not p.is_symlink()))
    return [p for row in zip_longest(*lists) for p in row if p]

def run():
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA недоступна. Очередь CPU не изменена.')
    torch.zeros(1,device='cuda')
    torch.cuda.synchronize()
    print('GPU —',torch.cuda.get_device_name(0))
    queue=paths()
    print('В очереди',len(queue),'FLAC. Готовые карты будут пропущены.')
    with (HOME/'gpu-four.lock').open('a') as guard, (HOME/'analysis.lock').open('a') as lock:
        try:
            fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Очередь GPU уже открыта.') from None
        stop=HOME/'STOP'
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print('Жду завершения текущих треков CPU. Это может занять несколько минут.')
            stop.touch()
            while True:
                try:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(2)
        stop.unlink(missing_ok=True)
        args=SimpleNamespace(device='cuda',maps_only=True,force=False,check=False)
        index=cache.load()
        records=json.loads((cache.pilot.ROOT/'catalog.json').read_text())
        ids={r['id'] for r in records.values()}
        errors=skipped=0
        for i,path in enumerate(queue,1):
            if shutil.disk_usage(HOME).free<8*2**30:
                raise RuntimeError('Меньше 8 ГиБ свободного места. Очередь приостановлена.')
            print(f'[{i}/{len(queue)}]',path)
            try:
                if cache.ready(index,path,ids):
                    skipped+=1
                    print('Быстрый пропуск · готово')
                    continue
                before=cache.stamp(path)
                uid=add(path,args)
                item=cache.entry(path,uid)
                if item[4]!=before:
                    raise RuntimeError('FLAC изменился во время анализа. Повтори проверку.')
                ids.add(uid)
                index[str(path)]=item
                cache.save(index)
            except Exception:
                errors+=1
                traceback.print_exc()
                torch.cuda.empty_cache()
        print('Без декодирования пропущено',skipped)
        print('Завершено. Ошибок',errors)
        return int(bool(errors))

if __name__=='__main__':
    try:
        os.nice(-5-os.nice(0))
    except PermissionError:
        pass
    print('Приоритет nice',os.nice(0))
    try:
        raise SystemExit(run())
    except KeyboardInterrupt:
        print('Остановлено. Для продолжения открой этот же ярлык.')
        raise SystemExit(130)
