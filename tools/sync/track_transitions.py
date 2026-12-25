"""Per-recording optional artistic transition smoothing.

Zero reproduces 0.0.4. No new hardware sends, no change to the original
map/beat envelope. Preserve RGB multiset (and dark pixels) at each step.
"""
from profile_paths import DATA_HOME
from functools import lru_cache
from itertools import groupby, permutations
from pathlib import Path
import colorsys
import json
import math
import os
import tempfile
import threading

PROFILE=DATA_HOME/'track-smoothness.json'
DEFAULT=0


def effective_smoothness(value, extra=False):
    """Transient global +5%, never saved into the per-recording profile."""
    if type(value) is not int or not 0<=value<=100 or type(extra) is not bool:
        raise ValueError("Неверная плавность")
    return min(100,value+(5 if extra else 0))


class TrackSmoothness:
    def __init__(self,path=None):
        self.path=Path(path) if path is not None else None
        self.lock=threading.RLock()
        self.track=None
        self.values={}
        if self.path:
            try:
                obj=json.loads(self.path.read_text())
                if obj.get("version")==1 and isinstance(obj.get("tracks"),dict):
                    self.values={k:v for k,v in obj["tracks"].items() if isinstance(k,str) and k.startswith("C · AI · ") and type(v) is int and 0<v<=100}
            except (OSError,ValueError,AttributeError,TypeError):
                pass

    def select(self,track):
        if not isinstance(track,str) or not track.startswith("C · AI · "):
            return
        with self.lock:self.track=track

    def value(self,track):
        with self.lock:return self.values.get(track,DEFAULT)

    def snapshot(self):
        with self.lock:
            return dict(track=self.track,value=self.values.get(self.track,DEFAULT),custom=self.track in self.values,default=DEFAULT)

    def set(self,track,value):
        if type(value) is not int and value is not None:
            raise ValueError("Плавность должна быть целым числом от 0 до 100")
        if value is not None and not 0<=value<=100:
            raise ValueError("Плавность вне диапазона")
        with self.lock:
            if not track or track!=self.track:
                raise ValueError("Трек сменился или ещё не определён. Обнови ползунок.")
            new=dict(self.values)
            if value:new[track]=value
            else:new.pop(track,None)
            if self.path:
                self.path.parent.mkdir(parents=True,exist_ok=True)
                fd,tmp=tempfile.mkstemp(prefix=self.path.name+".",suffix=".tmp",dir=self.path.parent)
                try:
                    with os.fdopen(fd,"w") as out:json.dump({"version":1,"tracks":new},out,ensure_ascii=False,indent=2)
                    os.replace(tmp,self.path)
                finally:
                    if os.path.exists(tmp):os.unlink(tmp)
            self.values=new
            return self.snapshot()


def _safe(f):
    # Original beats, recovery, authored fades and existing pixel gestures
    # always take priority. This deliberately leaves those exact frames alone.
    if not f.get("mapped") or not f.get("direct_fill"):
        return False
    if any(f.get(k) for k in ("impact","drum","lit","whole","hold","reserve_bass","ai_cut","ai_strong")):
        return False
    if any(k in f for k in ("native_gradient","ai_fade","ai_relight","ai_blackout","ai_gap","ai_pair","ai_omit","ai_fifth","ai_trail","ai_lattice","ai_sparse","ai_fill","ai_return","ai_relax","ai_entry","ai_snare","ai_drum","ai_cool_tail")):
        return False
    age,nxt=f.get("kick_age"),f.get("next_kick")
    return (type(age) in (int,float) and type(nxt) in (int,float) and
            age>=(22 if age+nxt<=72 else 31) and nxt>=20)


@lru_cache(maxsize=512)
def _hue(code):
    p=tuple(bytes.fromhex(code[1:]))
    return colorsys.rgb_to_hsv(*p)[0] if max(p)!=min(p) else None


@lru_cache(maxsize=4096)
def _project(target,old,step=0):
    """Move toward target hue but keep the target channel multiset exactly.
    This is a digital interpolation; at 2% there may be just 1 or 2 steps."""
    if target==old or target=="#000000" or old=="#000000":return target
    a,b=_hue(old),_hue(target)
    if a is None or b is None:return target
    progress=step/16
    h=(a+((b-a+.5)%1-.5)*progress)%1.
    rgb=tuple(bytes.fromhex(target[1:]))
    def score(v):
        hv=colorsys.rgb_to_hsv(*v)[0]
        return (abs((h-hv+.5)%1-.5),sum(abs(x-y) for x,y in zip(rgb,v)),v)
    return "#"+bytes(min(set(permutations(rgb)),key=score)).hex()


def _runs(p):
    return [(c,len(list(g))) for c,g in groupby(p)]


def _signature(pattern,target,base,f):
    # Detect changes in effect / instrument entry and in coarse *accent*
    # hue topology, not the original frame's intensity.
    layers=f.get("instrument_layers",{})
    cue=tuple(sorted((e.get("role",""),e.get("kind",""),e.get("time_ms",0))
                     for e in f.get("instrument_entrances",[]) if isinstance(e,dict)))
    hit=tuple(k for k,v in sorted(layers.items()) if isinstance(v,dict) and v.get("active"))
    co=[]
    n=len(target)
    for j in range(min(12,n)):
        i=j*n//min(12,n)
        h=_hue(target[i]) if target[i]!=base[i] else None
        co.append(None if h is None else round(h*6)%6)
    return (pattern or "",hit,cue,tuple(co))


class TransitionShaper:
    def __init__(self):
        self.states={}
        self.track=None
        self.amount=None

    def start_frame(self,track,amount):
        if track!=self.track or amount!=self.amount or not amount:
            self.states.clear()
        self.track=track;self.amount=amount

    def shape(self,channel,base,target,pattern,f):
        base=tuple(base);target=tuple(target)
        amount=self.amount or 0;t=f.get("position")
        if not amount or type(t) not in (int,float) or not math.isfinite(t):
            return target
        if len(base)!=len(target) or not target:return target
        prev=self.states.get(channel)
        sig=_signature(pattern,target,base,f)
        if prev and (t<prev["t"]-.10 or t-prev["t"]>2. or len(prev["out"])!=len(base)):
            prev=None  # seek or long gap
        if prev and prev["t"]==t and prev["input"]==target:
            return prev["out"]
        if not _safe(f) or (not pattern and channel!="fill"):
            # Original protected frames remain exact. Start the next
            # optional transition from this visible reference, not a stale
            # outline from before the beat.
            self.states[channel]={"t":t,"step_at":t,"sig":sig,"start":t,
                "old":target,"out":target,"base":base,"input":target}
            return target
        duration=.22+2.78*amount/100
        if prev is None:
            prev={"sig":sig,"start":t,"step_at":t,"old":base,"out":base,"base":base,"t":t}
        if len(target)==1:
            # Smooth tint shifts, without touching the baseline intensity.
            if sig!=prev["sig"]:
                prev=prev|{"sig":sig,"start":t,"old":prev["out"]}
            p=max(0.,min(1.,(t-prev["start"])/duration));p=p*p*(3-2*p)
            out=(_project(target[0],prev["old"][0],round(p*16)),)
            self.states[channel]=prev|{"t":t,"out":out,"base":base,"input":target}
            return out

        # Retarget continuously from the last displayed plan, not from an
        # older source frame. A change in original RGB/intensity is not
        # smoothed: retain its current budget and original background.
        working=[]
        for old,oldbase,b,want in zip(prev["out"],prev["base"],base,target):
            if b!=oldbase:
                if old==oldbase:
                    # The old portion belonged to the original, not the
                    # accessory color layer. Never hold the old background.
                    v=_project(want,b,0)
                else:
                    v=_project(want,old,0)
            elif sorted(bytes.fromhex(old[1:]))==sorted(bytes.fromhex(want[1:])):
                v=old
            else:
                v=_project(want,old,0)
            working.append(v)
        # In compact mode stay within one measured data-packet. Fine mode
        # cannot introduce more series than the raw target or original base.
        max_runs=12 if channel=="compact" and len(_runs(target))<=12 else max(len(_runs(target)),len(_runs(base)))
        if len(_runs(working))>max_runs:
            # Packet cost takes precedence; do not expand a bulk transaction.
            working=list(target)
        step_at=prev["step_at"]
        dt=max(0.,t-step_at)
        if dt>=.16:
            budget=max(1,min(len(target),round(len(target)*dt/duration)))
            i=0
            while i<len(target) and budget:
                if working[i]==target[i]:i+=1;continue
                j=i+1
                while j<len(target) and working[j]!=target[j] and target[j]==target[i]:j+=1
                width=min(budget,j-i);end=i+width
                proposal=working[:]
                proposal[i:end]=target[i:end]
                if len(_runs(proposal))<=max_runs:
                    working=proposal;budget-=width
                else:
                    proposal=working[:]
                    proposal[j-width:j]=target[j-width:j]
                    if len(_runs(proposal))<=max_runs:
                        working=proposal;budget-=width
                i=j
            step_at=t
        out=tuple(working)
        # No black-mask or per-pixel budget change, no extra packet ranges.
        self.states[channel]=dict(t=t,step_at=step_at,sig=sig,start=prev["start"],old=prev["old"],out=out,base=base,input=target)
        return out
