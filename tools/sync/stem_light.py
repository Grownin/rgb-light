"""Offline, separated-instrument envelopes. Time index is one 20 ms frame."""
from pathlib import Path
import colorsys
import json
import subprocess
import zlib
import re

from pilot_forms import ROOT
from pilot_analyze import atomic

NAMES=('vocals','bass','drums','other')
VERSION=1


def directory(uid):
    if not re.fullmatch(r'[a-f0-9]{64}-[0-9]+',uid):
        raise ValueError('Неверный ID дорожек')
    return ROOT.parent/'neural'/'stems'/uid


def complete(folder):
    return all((folder/(name+'.wav')).is_file() for name in NAMES)


def build(uid,folder):
    import numpy as np
    n=(int(uid.split('-')[1])+159)//160
    def rms(name):
        raw=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file','-i',str(folder/(name+'.wav')),
            '-ac','1','-ar','8000','-f','f32le','-'])
        x=np.frombuffer(raw,dtype='<f4')
        if abs(len(x)-n*160)>1600 or not np.isfinite(x).all():
            raise ValueError('Длина дорожки или отсчёты не совпадают')
        x=np.pad(x[:n*160],(0,max(0,n*160-len(x))))
        return np.sqrt(np.mean(x.reshape(n,160)**2,axis=1))

    def avg(x,k):
        return np.convolve(x,np.ones(min(len(x),k))/min(len(x),k),'same')

    def norm(x):
        return np.clip(x/max(.004,np.quantile(x,.96)),0,1)

    def attack(x):
        fast=avg(x,3)
        past=np.convolve(x,np.ones(12)/12,'full')[:len(x)]
        return np.maximum(0,fast-np.pad(past,(3,0))[:len(x)])

    vocal,bass,drums,other=map(rms,NAMES)
    total=vocal+bass+drums+other+.0001
    # Reduce stem leakage when a loud backing track masks a weak source.
    def presence(x,k):
        return avg(norm(x)*np.clip(x/total*5,0,1),k)
    voice=presence(vocal,35)
    low=presence(bass,19)
    kit=presence(drums,19)
    melody=presence(other,23)
    drum_hit=norm(attack(drums))
    drum_hit=np.maximum.reduce([np.pad(drum_hit,(3,3))[i:i+n] for i in range(7)])
    bass_hit=norm(attack(bass))
    bass_hit=avg(np.convolve(bass_hit,np.exp(-np.arange(20)/7),'full')[:n],5)
    bass_hit=np.clip((bass_hit-.35)/1.9,0,1)
    # Sustained co-activity is distinct from a single loud stem.
    layers=np.stack([voice,low,kit,melody])
    joint=avg(np.sort(layers,axis=0)[1],49)
    data=np.stack([voice,low,kit,melody,bass_hit,drum_hit,joint],axis=1)
    payload=dict(version=VERSION,id=uid,frames=np.rint(255*np.clip(data,0,1)).astype('uint8').tolist())
    atomic(folder/'light.z',zlib.compress(json.dumps(payload,separators=(',',':')).encode()))


def load(uid):
    try:
        path=directory(uid)
        from map_io_0216 import load as load_map
        data=load_map(path/'light.z',uid,'light')
        rows=data['frames']
        if (data['version']==VERSION and data['id']==uid and (path/'light.z').is_file()
                and len(rows)==(int(uid.split('-')[1])+159)//160 and
                all(len(r)==7 and all(type(x)==int and 0<=x<=255 for x in r) for r in rows)):
            return rows
    except (OSError,ValueError,KeyError,TypeError,zlib.error):
        pass
    return None


def apply(rows,t,f):
    v,b,d,m,soft,_,joint=[x/255 for x in rows[min(len(rows)-1,t//2)]]
    hit=rows[min(len(rows)-1,max(0,t-f['kick_age'])//2)][5]/255
    f.update(bass_attack=soft,stem_voice=v,stem_low=b,stem_kit=d,stem_other=m,stem_joint=joint)
    if any(k in f for k in ('ai_gap','ai_lattice','ai_sparse','ai_fade','native_gradient')):
        return
    f['stem_color']=True
    # Same scheduled strikes, no extra flash train on a sustained low note.
    f['ai_hit_gain']=min(1.06,f.get('ai_hit_gain',1.)*(.66+.40*hit))
    f['ai_bass']=min(.38,max(f.get('ai_bass',0.)*.26,soft*.38))
    f['ai_motion']=f.get('ai_motion',0.)+.16*joint+.11*(m-.45)
    if joint>.45:
        mood='Ансамбль'
    elif v>max(.20,m):
        mood='Голос'
    elif d>.35 and b>.25:
        mood='Ритм'
    elif m>.24:
        mood='Мелодия'
    else:
        mood='Воздух'
    f['ai_effect']+=' · '+mood


def colour(pixel,f):
    h,s,level=colorsys.rgb_to_hsv(*pixel)
    v=f['stem_voice']
    # Preserve the cold/warm family of the original artist. Green moves
    # towards gold, blue towards rose. Keep the value budget constant.
    delta=min(.29,max(-.29,((h+.5)%1-.5)*-.65))
    if .42<h<.58:
        delta=.29*(h-.5)/.08
    h=(h+delta*min(.85,v*.94)+.055*(f['stem_other']-.36))%1
    s=min(1.,s+.15*f['stem_joint']+.06*f['stem_low'])
    return colorsys.hsv_to_rgb(h,s,level)
