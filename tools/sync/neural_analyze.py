"""Explicit pilot selection only. All temporary audio stays in an isolated directory."""
import argparse
from functools import lru_cache
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import math
import tempfile
import time
import zlib
from pilot_forms import NAMES,ROOT
from pilot_analyze import decode,atomic
import neural_map as nm
import stem_light


def ticks(values,duration):
    result=set()
    for t in values:
        t=float(t)
        if not math.isfinite(t) or t<-.1 or t>duration+.5:
            raise ValueError("Недопустимое время модели")
        result.add(max(0,min(round(duration*100),round(t*100))))
    return sorted(result)


def group_notes(notes,duration):
    groups={k:[] for k in nm.GROUPS}
    for pitch,t in notes:
        for k,pitches in nm.GROUPS.items():
            if pitch in pitches:
                groups[k].append(t)
                break
    return {k:ticks(v,duration) for k,v in groups.items()}


@lru_cache(maxsize=1)
def drum_model(device):
    import adtof_pytorch as ad
    model=ad.create_frame_rnn_model(ad.calculate_n_bins())
    model.eval()
    model=ad.load_pytorch_weights(model,str(ad.get_default_weights_path()),strict=False)
    return model.to(device)


def transcribe(path,device,duration):
    import adtof_pytorch as ad
    import torch
    model=drum_model(device)
    x=ad.load_audio_for_model(str(path)).to(device)
    with torch.no_grad():
        pred=model(x).cpu().numpy()
    picker=ad.PeakPicker(thresholds=ad.FRAME_RNN_THRESHOLDS,fps=100)
    peaks=picker.pick(pred,labels=ad.LABELS_5,label_offset=0)[0]
    midi=ad.activations_to_pretty_midi(peaks,velocity=100,note_duration=.1,program=1,is_drum=True)
    notes=[(n.pitch,n.start) for instrument in midi.instruments
           for n in instrument.notes]
    result=group_notes(notes,duration)
    if notes and not any(result.values()):
        raise ValueError("Неизвестная раскладка ударных MIDI")
    return result


def fill_missing(m):
    if m['beats'] and m['segments']:
        return
    data=json.loads(zlib.decompress((ROOT/(m['id']+'.rgbz')).read_bytes()))
    if data['id']!=m['id'] or abs(data['duration_samples']/data['rate']-m['duration'])>.02:
        raise ValueError('Не совпадает исходная карта')
    end=round(m['duration']*100)
    if not m['beats']:
        m['beats']=[t for t,q in data['beats'] if q>=135 and t<end]
        m['beat_source']='pilot' if m['beats'] else 'unmetered'
        m['bpm']=0
    if not m['segments']:
        changes={'quiet':'break','breakdown':'break','build':'build','drop':'chorus'}
        sections=[(t,label) for t,label,q in data['sections'] if t<end]
        for i,(t,label) in enumerate(sections):
            stop=sections[i+1][0] if i+1<len(sections) else end
            m['segments'].append([t,stop,changes.get(label,'verse')])
        m['section_source']='pilot'
    print('Запасной анализ · ритм',m.get('beat_source','AI'),
          '· секции',m.get('section_source','AI'),flush=True)


def infer(device,duration,uid):
    import allin1_infer
    import torch
    start=time.monotonic()
    if device=='cuda':
        torch.cuda.reset_peak_memory_stats()
    result=allin1_infer.analyze('mix.wav',device=device,keep_byproducts=True,multiprocess=False,
                               demix_dir='demix',spec_dir='spec')
    if isinstance(result,(list,tuple)):
        result,=result
    timings={'structure':round(time.monotonic()-start,3)}
    segments=[[max(0,round(s.start*100)),min(round(duration*100),round(s.end*100)),str(s.label)]
              for s in result.segments if s.end>0 and s.start<duration]
    tracks=list(Path('.').rglob('drums.wav'))
    if len(tracks)!=1:
        raise RuntimeError("Demucs не сохранил единственную дорожку drums.wav")
    m=dict(id=uid,analyzer_version=nm.VERSION,duration=duration,device=device,
           beats=ticks(result.beats,duration),downbeats=ticks(result.downbeats,duration),
           segments=segments,bpm=float(result.bpm or 0),seconds=timings)
    if device=='cuda':
        m['structure_peak_mib']=round(torch.cuda.max_memory_allocated()/2**20)
        del result
        torch.cuda.empty_cache()
    for label,path in [('mix',Path('mix.wav')),('drums',tracks[0])]:
        print("ADTOF ·",label,flush=True)
        start=time.monotonic()
        try:
            m[label]=transcribe(path,device,duration)
        except RuntimeError as exc:
            if device!='cuda' or 'CUDNN_STATUS_NOT_SUPPORTED' not in str(exc):
                raise
            print("ADTOF ·",label,"· повтор на CPU после ошибки cuDNN",flush=True)
            m[label]=transcribe(path,'cpu',duration)
        timings[label]=round(time.monotonic()-start,3)
    fill_missing(m)
    return nm.validate(m,uid,duration)


def analyze(index,args):
    name=NAMES[index]
    path=Path(json.loads((ROOT/'tracks.json').read_text())[index]).resolve(strict=True)
    process(name,path,args)


def process(name,path,args,uid=None):
    if path.suffix.lower() not in ('.flac','.mp3','.opus','.ape'):
        raise ValueError('Поддерживается FLAC, MP3, Opus или APE')
    start=time.monotonic()
    if uid is None:
        uid,pcm=decode(path)
        del pcm
    duration=int(uid.rsplit('-',1)[1])/8000
    if uid!=json.loads((ROOT/'catalog.json').read_text())[name]['id']:
        raise ValueError("Аудио отличается от пилотной записи")
    print(name,round(duration,2),'с · ID проверен',flush=True)
    dest=nm.filename(uid)
    if args.check:
        print('Карта AI', 'есть' if dest.exists() else 'ещё не создана')
        return
    folder_out=stem_light.directory(uid)
    reuse=False
    maps_only=getattr(args,"maps_only",False)
    if stem_light.complete(folder_out) and not stem_light.load(uid):
        stem_light.build(uid,folder_out)
    if dest.exists() and not args.force:
        try:
            m=nm.validate(json.loads(zlib.decompress(dest.read_bytes())),uid,duration)
            if maps_only or args.device in ('auto',m['device']):
                if stem_light.complete(folder_out) or (maps_only and stem_light.load(uid)):
                    print('Уже обработан',m['device'],m['seconds'])
                    return
                reuse=True
        except (ValueError,KeyError,TypeError,zlib.error):
            pass
    import torch
    device=('cuda' if torch.cuda.is_available() else 'cpu') if args.device=='auto' else args.device
    if device=='cuda' and not torch.cuda.is_available():
        raise RuntimeError("Нет CUDA. Проверь nvidia-smi или выбери CPU.")
    print('Устройство',device,flush=True)
    old=Path.cwd()
    with tempfile.TemporaryDirectory(dir=nm.HOME) as folder:
        try:
            os.chdir(folder)
            subprocess.run(['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file',
                '-i',str(path),'-map','0:a:0','-map_metadata','-1','-ac','2','-ar','44100',
                '-c:a','pcm_s24le','mix.wav'],check=True)
            # Retain all four full-length sources, even if transcription fails.
            from allin1_infer.demix import demix
            folder_out.parent.mkdir(parents=True,exist_ok=True)
            prepared=Path('demix/htdemucs/mix')
            if not stem_light.complete(folder_out):
                demix([Path('mix.wav')],Path('demix'),device)
                if not stem_light.complete(prepared):
                    raise RuntimeError('Не все дорожки сохранены')
                if maps_only:
                    folder_out.mkdir(exist_ok=True)
                    stem_light.build(uid,prepared)
                    (prepared/'light.z').replace(folder_out/'light.z')
                else:
                    folder_out.mkdir(exist_ok=True)
                    for source in stem_light.NAMES:
                        (prepared/(source+'.wav')).replace(folder_out/(source+'.wav'))
                    stem_light.build(uid,folder_out)
            if reuse:
                return
            prepared.mkdir(parents=True,exist_ok=True)
            for source in stem_light.NAMES:
                if not (prepared/(source+'.wav')).exists():
                    os.link(folder_out/(source+'.wav'),prepared/(source+'.wav'))
            m=infer(device,duration,uid)
        finally:
            os.chdir(old)
    m['seconds']['total']=round(time.monotonic()-start,2)
    payload=zlib.compress(json.dumps(m,allow_nan=False,separators=(',',':')).encode())
    dest.parent.mkdir(exist_ok=True)
    if dest.exists():
        atomic(dest.with_suffix('.previous'),dest.read_bytes())
    atomic(dest,payload)
    summary=dict(track=name,device=device,seconds=m['seconds'],size=len(payload),sections=len(m['segments']),
                 beats=len(m['beats']),selected_kicks=len(nm.Score(m).kicks),
                 **{src:{k:len(v) for k,v in m[src].items()} for src in ('mix','drums')})
    print(summary,flush=True)
    with (nm.HOME/'results.jsonl').open('a') as fp:
        print(json.dumps(summary,ensure_ascii=False),file=fp)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('numbers',type=int,nargs='+',choices=range(1,len(NAMES)+1))
    parser.add_argument('--device',choices=('auto','cpu','cuda'),default='auto')
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--force',action='store_true')
    args=parser.parse_args()
    nm.HOME.mkdir(parents=True,exist_ok=True)
    with (nm.HOME/'analysis.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        failed=False
        for i in dict.fromkeys(args.numbers):
            try:
                analyze(i-1,args)
            except Exception:
                import traceback
                traceback.print_exc()
                failed=True
        return int(failed)


if __name__=='__main__':
    sys.exit(main())
