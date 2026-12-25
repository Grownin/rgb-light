"""Small offline sidecar. Playback never imports the ML runtime."""
from bisect import bisect_right
import json
import math
import colorsys
import stem_light
import zlib
from pilot_forms import ROOT
from neural_dynamics import Dynamics, smooth, colour

HOME=ROOT.parent/'neural'
PREFIX='C · AI · '
VERSION='neural-1'
# General MIDI percussion families used by ADTOF.
GROUPS={'kick':(35,36),'snare':(37,38,39,40),'hat':(42,44,46),
        'tom':(41,43,45,47,48,50),'cymbal':(49,51,52,53,55,57,59)}


def filename(uid):
    return HOME/'maps'/(uid+'.json.z')


def validate(m,uid,duration):
    if m['analyzer_version']!=VERSION or m['id']!=uid:
        raise ValueError("Карта другой версии или записи")
    if not isinstance(m["segments"],list) or not 0<duration or abs(m['duration']-duration)>.02 or not math.isfinite(m['duration']):
        raise ValueError("Длительность не совпадает")
    def times(seq):
        if seq!=sorted(seq) or any(type(t)!=int or not 0<=t<=duration*100+2 for t in seq):
            raise ValueError("Неверные метки времени")
    for key in ('beats','downbeats'):
        times(m[key])
    if not m['segments'] or (not m['beats'] and m.get('beat_source')!='unmetered'):
        raise ValueError("Нет структуры или сетки долей")
    times([s[0] for s in m['segments']])
    for start,end,label in m['segments']:
        times([start,end])
        if not isinstance(label,str) or len(label)>48:
            raise ValueError("Некорректная секция")
    for src in ('mix','drums'):
        for key in GROUPS:
            times(m[src][key])
    return m


def load(data):
    uid=data['id']
    from map_io_0216 import load as load_map
    raw=load_map(filename(uid),uid,'c')
    return Score(validate(raw,uid,data['duration_samples']/data['rate']))


def near(seq,t,r):
    j=bisect_right(seq,t)
    return (j>0 and t-seq[j-1]<=r) or (j<len(seq) and seq[j]-t<=r)


class Score:
    def __init__(self,m):
        self.m=m
        self.dynamics=None
        self.starts=[s[0] for s in m['segments']]
        self.kicks=[]
        self.accents=[]
        # Agreement is evidence, not a calibrated model probability. Never
        # generate a kick from a beat-grid tick alone.
        for drum in ('kick','snare','tom','cymbal','hat'):
            x,y=m['mix'][drum],m['drums'][drum]
            for t in sorted(set(x+y)):
                both=near(x,t,5) and near(y,t,5)
                if not both and not (drum=='kick' and near(m['beats'],t,6)):
                    continue
                if drum=='kick':
                    if self.kicks and t-self.kicks[-1][0]<10:
                        continue
                    self.kicks.append((t,235 if both else 182,70 if both and near(m['downbeats'],t,6) else 0))
                elif both:
                    self.accents.append((t,drum))
        # Suppress repeated detections across nearby mix/stem note times.
        self.accents.sort()
        filtered=[]
        kick_times=[x[0] for x in self.kicks]
        for t,drum in self.accents:
            if filtered and t-filtered[-1][0]<40:
                continue
            if drum in ('tom','snare') and near(kick_times,t,39):
                continue
            if drum in ('tom','snare'):
                filtered.append((t,drum))
        self.accents=filtered
        self.times=[t for t,_ in self.accents]
        self.beats=m['beats']
        self.downbeats=m['downbeats']

    def apply(self,t,f):
        i=bisect_right(self.starts,t)-1
        if i<0 or t>=self.m['segments'][i][1]:
            return
        start,end,label=self.m['segments'][i]
        f['pilot_status']=f['pilot_status'].replace('B · ','',1)+' · '+label
        f.update(ai_section=label,ai_age=(t-start)/100,ai_left=(end-t)/100,
                 ai_downbeat=near(self.downbeats,t,6))
        j=bisect_right(self.times,t)
        if j and t-self.times[j-1]<36:
            f.update(ai_drum=self.accents[j-1][1],ai_decay=min(1.,(36-t+self.times[j-1])/22))


def paint(frame,f,base=None):
    """Keep all sharp dips on the existing kick schedule or isolated bass events."""
    if 'ai_pair' in f:
        return [f['ai_pair_color']]*len(frame)
    if 'ai_fade' in f:
        v=f['ai_fade']
        return [(0.,.15*v,.51*v)]*len(frame)
    if 'ai_relight' in f:
        v=f['ai_relight']
        return [(0.,.55*v*v,.77*v)]*len(frame)
    if 'ai_omit' in f:
        return [colorsys.hsv_to_rgb(.73+.065*math.cos(f['ai_riff_phase']*.67),.96,.69)]*len(frame)
    if f.get('ai_lattice'):
        return [(0.,.48,.52)]*len(frame)
    label=f['ai_section']
    loud=label in ('chorus','solo','drop')
    calm=label in ('intro','outro','start','end','silence','break')
    amount=smooth(min(f['ai_age'],f['ai_left'])/1.5)
    energy=f.get('ai_power',.5)
    rise=f.get('ai_rise',0.)
    density=f.get('genre_activity',.5)
    # Brightest passages use the full chosen budget, not a higher cap.
    level=.59+.26*energy+.09*rise
    level+=amount*(.14 if loud else -.27*(1-density) if calm else .035)
    if label in ('start','end','silence'):
        level*=.25+.75*energy
    hue=.5+.5*math.cos(.36*f['position'])
    rgb=(1.,0.,1.-.65*amount) if loud else (.1+.65*hue,0.,1.)
    # In dense runs, recover by the next available BLE frame (~200 ms).
    dense=f['kick_age']+f['next_kick']<=72
    strength=1-smooth((f['kick_age']-10)/12) if dense else 1-smooth((f['kick_age']-14)/17)
    level+=.12*f.get('ai_pressure',0.)*(1-density)
    depth=.58+.15*energy+(.055 if loud else 0.)+(.055 if f.get('ai_strong') else 0.)
    if f.get('ai_metal'):
        level+=.14+.1*f.get('ai_build',0.)
        depth=.91 if f['ai_nu'] or f.get('ai_fill') else .83
    level+=f.get('ai_lift',0.)
    if 'ai_relax' in f:
        level=min(1.,level)*(1-f['ai_relax'])
        depth*=1-.65*f['ai_relax']
    # Leave more light between the hits in sustained, dense climaxes.
    crest=f.get('ai_crest',0.)
    depth-=.24*crest
    # A soft bass dip carries over the release instead of flashing full white.
    if 'ai_fifth' in f:
        strength=0.
    dip=max(strength*depth*f.get('ai_hit_gain',1.),.55*f.get('ai_bass',0.))
    if f.get('ai_drum') in ('tom','snare') and not strength and f['next_kick']>30:
        level+=.16*f['ai_decay']
    if 'ai_gap' not in f:
        level+=.30*f.get('ai_note',0.)
    level+=.065*f.get('ai_spark',0.)+.35*f.get('ai_swell',0.)
    if f.get('ai_sparse'):
        return [(.07,.0,.26)]*len(frame)
    if 'ai_gap' in f:
        level+=.24*f.get('ai_return',0.)
        level=min(1.,level)*(1-.69*f['ai_gap'])+.20*f['ai_note']
    if 'ai_snare' in f:
        # A bright background clips additive accents. Carve a soft notch.
        level=min(1.,level)*(1-.50*f['ai_snare'])
    if 'ai_motion' in f:
        level=min(1.,level)*(1+f['ai_motion'])
    level=min(1.,level)*(1-dip)*(1-.84*f.get('ai_cut',0.))
    level=max(0.,level)
    if label not in ('start','end','silence') and not f.get('ai_blackout'):
        level=max(.13,level)
    pixel=tuple(level*v for v in rgb)
    if 'ai_index' in f:
        pixel=colour(pixel,base,f)
    if 'ai_tint' in f:
        h,s,mix=f['ai_tint']
        target=colorsys.hsv_to_rgb(h,s,level)
        pixel=tuple(x+(y-x)*mix for x,y in zip(pixel,target))
        # A colour crossfade should not introduce a spurious brightness dip.
        peak=max(pixel)
        if peak:
            pixel=tuple(x*level/peak for x in pixel)
    if f.get('ai_entry') or f.get('ai_fill'):
        amount=(.68-.52*crest)*f.get('ai_entry',0.)+.35*bool(f.get('ai_fill'))
        pixel=tuple(x+(level-x)*min(1.,amount) for x in pixel)
    if 'ai_overlay' in f:
        color,weight=f['ai_overlay']
        # Cross through blue instead of mixing opposing red/green channels.
        if (pixel[0]>pixel[2] and color[1]>color[2]) or (pixel[1]>pixel[2] and color[0]>color[2]):
            color=(0.,0.,1.)
        pixel=tuple(x+(level*y-x)*weight for x,y in zip(pixel,color))
        peak=max(pixel)
        if peak:
            pixel=tuple(x*level/peak for x in pixel)
    if f.get('stem_color'):
        pixel=stem_light.colour(pixel,f)
    if f.get('ai_smooth_voice') and 'ai_gap' not in f:
        h=.69+.085*math.cos(.48*f['position'])+.115*f['stem_voice']
        pixel=colorsys.hsv_to_rgb(h,.91-.25*f.get('ai_spark',0.)*bool(f.get('ai_sheen')),.68+.14*f['stem_voice'])
    if f.get('ai_cool_tail'):
        # At 1% there are only two RGB units. Keep one through the fade.
        level=max(.251,level)
        pixel=(0.,min(pixel[1],.89*level),level)
    return [pixel]*len(frame)
