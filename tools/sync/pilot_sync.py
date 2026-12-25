"""Manual track choice. Verify against the loopback signal before looking ahead."""
from bisect import bisect_right
from collections import deque
import json
import os
from pathlib import Path
import time
import math
import re
import zlib

from music_engine import NOTE_NAMES
from pilot_analyze import ROOT, VERSION, Envelope
from pilot_forms import NAMES
from pilot_kicks import schedule, style_events
import artist_colors
import neural_map
import stem_light
from color_zones import LayerEntries, ROLE_NAMES, TonePlan, TONE_NAMES
import neural_dynamics
from neural_reactions import Reactions, HatPairs, BassLights, ArrangementCues
from pilot_genre import Profile
from pilot_phrases import Phrases
from pilot_arrangement import Arrangement
from pilot_layers import Layers, paint_layer, FAST
from pilot_passages import Passages, paint as paint_passage
from weak_percussion import WeakPercussion
from catalog_effects import CatalogPlan

from profile_paths import STATE_HOME
CLOCK = STATE_HOME/"pilot.clock"


def player_time(uid):
    try:
        track,stamp,position = json.loads(CLOCK.read_bytes())
        elapsed = time.monotonic()-stamp
        if track==uid and 0<=elapsed<.12 and math.isfinite(position):
            return max(0.,position+elapsed)
    except (OSError,TypeError,ValueError):
        pass
    return None


LIVE = "A · Импакт"
WINDOW = 128
MASK = (1<<WINDOW)-1


def signatures(values):
    bits = 0
    for i,value in enumerate(values):
        bits = ((bits<<1) | (value>values[max(0,i-3)])) & MASK
        yield bits


def differences(values):
    return [max(0,b-a) for a,b in zip(values,values[3:])]


def corr(a,b):
    n = len(a)
    x,y = sum(a),sum(b)
    denom = (n*sum(k*k for k in a)-x*x)*(n*sum(k*k for k in b)-y*y)
    return (n*sum(i*j for i,j in zip(a,b))-x*y)/math.sqrt(denom) if denom else 0.


class Tracker:
    def __init__(self,reference,half):
        self.reference = reference
        self.phases = [reference,*half]
        self.indexes = [list(signatures(x)) for x in self.phases]
        self.phase = 0
        self.reset()

    def reset(self):
        self.env = Envelope()
        self.history = deque(maxlen=WINDOW)
        self.pos = None
        self.wait = 0
        self.confidence = 0.

    def acquire(self,live):
        sig = next(reversed(list(signatures(live))))
        # Hamming distance shortlists possible positions before exact correlation.
        candidates = []
        for phase,index in enumerate(self.indexes):
            self.reference = self.phases[phase]
            for quality,pos in self.shortlist(index,sig,live):
                candidates.append((quality,pos,phase))
        if not candidates:
            return None
        quality,pos,phase = max(candidates)
        second = max((q for q,t,_ in candidates if abs(t-pos)>4),default=0)
        if quality>=.978 and quality-second>.018:
            self.reference = self.phases[phase]
            self.phase = phase
            self.confidence = quality
            return pos
        return None

    def shortlist(self,index,sig,live):
        best = [(sig^x).bit_count() for x in index]
        del best[:WINDOW-1]
        if not best or min(best)>37:
            return []
        matches = []
        for _ in range(4):
            k = best.index(min(best))
            center = k+WINDOW
            matches.append(self.refine(live,center,2))
            for j in range(max(0,k-5),min(len(best),k+6)):
                best[j] = 200
        return matches

    def refine(self,live,center,radius):
        onset = differences(live)
        def metric(end):
            cut = self.reference[end-len(live):end]
            return .55*corr(onset,differences(cut))+.45*corr(live,cut)
        return max(((metric(t),t) for t in range(max(len(live),center-radius),
                    min(len(self.reference),center+radius)+1)),default=(0,None))

    def feed(self,pcm):
        chunk = [self.env.tick(pcm[i:i+80]) for i in range(0,len(pcm),80)]
        if max(chunk)<32:
            self.reset()
            return
        self.history.extend(chunk)
        if len(self.history)<WINDOW:
            return
        live = list(self.history)
        if self.pos is not None:
            end = self.pos+len(chunk)
            if end>len(self.reference):
                self.reset()
                return
            # Fast loss of lock on a seek, plus a slower drift correction.
            tail = self.reference[end-16:end]
            if corr(live[-16:],tail)<.48:
                self.reset()
                return
            self.pos = end
            self.wait -= 1
            if self.wait<=0:
                q,pos = self.refine(live[-64:],end,2)
                if q<.73:
                    self.reset()
                    return
                self.pos,self.confidence,self.wait = pos,q,4
        else:
            self.wait -= 1
            if self.wait<=0:
                self.pos = self.acquire(live)
                self.wait = 6


def load_track(name):
    # Only catalog IDs are used as filenames, including selected albums.
    from catalog_index_0216 import snapshot
    from map_io_0216 import load,validate_b
    uid=snapshot(ROOT).row(name)["id"]
    return validate_b(load(ROOT/(uid+".rgbz"),uid,"b"),uid,VERSION)


class Pilot:
    def __init__(self):
        self.name = LIVE
        self.tracker = None
        self.mix = 0.
        self.last = None
        self.message = ""
        self.family = 0.
        self.base_color = None
        self.warm_until = -1.
        self.hot = 0.
        self.weak_percussion = None
        self.catalog_plan = None

    def select(self,name):
        self.anchor_matcher=None
        self.name = name
        self.weak_percussion = None
        self.catalog_plan = None
        self.neural = None
        self.ai_phrases = None
        self.reactions = None
        self.cues = None
        self.stems = None
        self.layer_entries = None
        self.tone_plan = None
        self.missing_ai = False
        name = name.removeprefix(neural_map.PREFIX)
        self.hot = 0.
        self.warm_until = -1.
        self.tracker = None
        self.message = ""
        self.break_start = None
        if name==LIVE:
            return
        try:
            data = load_track(name)
            if self.name.startswith(neural_map.PREFIX):
                try:
                    self.neural=neural_map.load(data)
                    if data.get("details") and len(data["details"])==len(data["frames"]):
                        self.neural.dynamics=neural_map.Dynamics(data,self.neural)
                except (OSError,ValueError,KeyError,IndexError,TypeError,zlib.error):
                    self.missing_ai=True
            # Exact packed shortlist has proven identical decisions on 1000
            # actual 82-minute-map windows; ordinary tracks keep old Tracker.
            if data.get("duration_samples",0)>1200*data.get("rate",8000):
                from fingerprint_index_0216 import PackedTracker
                self.tracker=PackedTracker(data["fingerprint"],data["half"])
            else:
                self.tracker=Tracker(data["fingerprint"],data["half"])
            self.data = data
            self.base_color,genres,tag = artist_colors.settings(name)
            self.profile = Profile(genres,tag,data)
            self.beats = [t for t,q in data["beats"] if q>=135]
            try:
                self.style = json.loads((ROOT/"styles.json").read_text()).get(data["id"],{})
                if not isinstance(self.style,dict):
                    self.style = {}
            except (OSError,ValueError,AttributeError):
                self.style = {}
            if self.neural:
                self.style={}
                self.beats=self.neural.beats
            self.smooth_until = self.style.pop("smooth_until",0)
            self.blue_intro = self.style.pop("blue_intro",0)
            speed = self.style.pop("gradient_speed",None)
            self.gradient_speed = speed if type(speed) is int and 1<=speed<=100 else None
            self.layers = Layers(data,self.style)
            self.passages = Passages(data,self.style)
            for start,end,kind,_ in self.layers.sections:
                if kind in FAST:
                    self.passages.exclude_sparse(start,end)
            # Score new drum candidates before applying user peak preferences.
            self.candidates = style_events(data,self.style,self.passages)
            # Manual pilot arrangements take precedence. Unstyled maps are
            # directed entirely by their audio, with no catalog or title lookup.
            self.auto = Arrangement(data) if not self.neural and not self.style and data.get("details") else None
            self.phrases=None
            if self.auto and self.auto.texture and self.gradient_speed and self.smooth_until:
                self.phrases=Phrases(data,self.auto.texture,round(100*self.smooth_until))
            if self.auto:
                self.candidates = self.auto.events(self.candidates)
            if self.neural:
                self.candidates=self.neural.kicks
                genre=self.profile.name
                if genre=='инди-поп' and not self.base_color:
                    self.base_color=[(.38,.95,1.),(.23,.92,1.)]
                if self.neural.dynamics:
                    self.stems=stem_light.load(data["id"])
                    if self.stems:
                        self.cues=ArrangementCues(self.stems,self.neural,genre)
                        self.layer_entries=LayerEntries(
                            self.stems,self.neural.m["segments"],frames=data["frames"],
                            chroma=data.get("chroma",()))
                        self.tone_plan=TonePlan(data["frames"],self.stems)
                    self.reactions=Reactions(data,self.neural,genre)
                if self.neural.dynamics and (genre.endswith('метал') or genre=='электроника'):
                    self.ai_phrases=neural_dynamics.Phrases(data,self.neural,genre)
                    self.candidates=sorted(self.candidates+[(t,235,0) for t in self.ai_phrases.fills])
            self.sensitivity = self.cursor = self.last_kick = None
            self.full = False
            self.boundaries = [s[0] for s in data["sections"]]
        except (OSError,ValueError,IndexError,KeyError,TypeError,zlib.error):
            self.tracker = None
            self.message = "Нет карты · Импакт"

    def apply(self,pcm,f,cfg,transport,sparse_transport=0.,*,anchor=None,anchor_now=None):
        name = cfg["pilot"]
        if name!=self.name:
            self.select(name)
        if not self.tracker:
            if self.message:
                f["pilot_status"] = self.message
            return
        tracker = self.tracker
        direct = player_time(self.data["id"]) if anchor is None else None
        reacquired=False
        if anchor is not None:
            from sync_position import AnchoredMatcher
            if getattr(self,"anchor_matcher",None) is None:
                self.anchor_matcher=AnchoredMatcher(tracker)
            now=time.monotonic() if anchor_now is None else anchor_now
            result=self.anchor_matcher.feed(pcm,anchor,now)
            f["sync_lock"]=result.diagnostic(anchor,now)
            if result.position is None:
                f["pilot_status"]="Синхронизация V2 · удерживаю последний свет ("+result.reason+")"
                if self.weak_percussion is not None:self.weak_percussion.reset()
                return
            position=result.position
            reacquired=result.reacquired
        elif direct is None:
            tracker.feed(pcm)
            if tracker.pos is None:
                f["pilot_status"] = "Поиск позиции · Импакт"
                if self.weak_percussion is not None:
                    self.weak_percussion.reset()
                return
            position = (tracker.pos+.25*tracker.phase)/100
        else:
            if tracker.pos is not None:
                tracker.reset()
            position = direct
        advance = round(100*min(.48,transport+(.0 if direct is not None else .03)+max(0,-cfg["offset"])/1000))
        soft = cfg["blink"]=="Мягкий ритм"
        if self.neural and soft and cfg["mode"]=="Авто" and not transport:
            advance+=4
        if self.ai_phrases and soft and cfg["mode"]=="Авто":
            advance+=4  # one audio block of producer / radio queue time
        if soft:
            if self.phrases and cfg["mode"]=="Авто":
                # Direct fills measured 38–39 ms, bulk frames ~200 ms.
                # Blend between the leads without jumping back at the handoff.
                intro=self.phrases.intro/100
                if position<self.smooth_until+1:
                    lead=.04+.04*max(0.,min(1.,intro+1-position))
                    bulk=max(.20,transport)
                    blend=max(0.,min(1.,position-self.smooth_until+1))
                    lead+=(bulk-lead)*blend
                    lead+=(transport-bulk)*max(0.,position-self.smooth_until)
                    advance+=round(100*(lead-transport))
                elif self.phrases.treble:
                    a,b=self.phrases.treble_start/100,self.phrases.treble_end/100
                    if a-1<=position<b+1:
                        # Switch between the measured direct and bulk latencies gradually.
                        mix=max(0.,min(1.,position-a+1,b-position))
                        lead=.04*mix+.20*(1-mix)
                        if position>=b:
                            lead+=(transport-.20)*(position-b)
                        advance+=round(100*(lead-transport))
            extra = max(0,min(95,round(100*(sparse_transport-transport))))
            advance = self.passages.ahead(round(position*100),advance,advance+extra)
        t = round(position*100)+advance
        if t>=len(tracker.reference):
            if position>=len(tracker.reference)/100+.2:
                if self.weak_percussion is not None:
                    self.weak_percussion.reset()
                return
            t=len(tracker.reference)-1
        d = self.data
        f.update(pilot_status=("C · Привязка V2 · " if anchor is not None else "B · Плеер · " if direct is not None else "B · ")+name, position=position,
                 sync_quality=None if direct is not None else round(tracker.confidence*100), advance=advance*10)
        if self.missing_ai:
            f["pilot_status"]+=" · Нет карты AI, Legacy"
        elif self.neural:
            self.neural.apply(t,f)
            if soft and cfg["mode"]=="Авто" and "ai_section" in f:
                f["direct_fill"]=True
        if self.sensitivity != cfg["sensitivity"]:
            self.sensitivity = cfg["sensitivity"]
            self.kicks = schedule(self.candidates,self.sensitivity)
            self.ticks = [tick for tick,_ in self.kicks]
            self.layers.prepare(self.ticks)
            if self.reactions:
                self.bass_lights=BassLights(self.stems,self.ticks) if self.stems else None
                self.hats=HatPairs(self.neural,self.ticks,len(tracker.reference),self.profile.name)
        # Use successive playhead crossings, including when BLE latency changes.
        # Never replay a missed sequence after a seek or a stalled producer.
        if reacquired:
            self.cursor=t
            # A previously crossed kick is timing context, not a fresh hit.
            previous=bisect_right(self.ticks,t)
            self.last_kick=self.ticks[previous-1] if previous else None
            self.full=False
        elif self.cursor is None or t-self.cursor>12 or t<self.cursor-6:
            self.cursor = t-4
            self.last_kick = None
            self.full = False
        index = bisect_right(self.ticks,t)
        hit = index>0 and self.ticks[index-1]>self.cursor
        self.cursor = max(t,self.cursor)
        if hit:
            self.last_kick,self.full = self.kicks[index-1]
        until = self.ticks[index]-t if index<len(self.ticks) else 1000
        f.update(mapped=True,impact=hit,drum=hit,modulation=False,
                 onset=hit or f["melody_onset"],whole=self.full and hit,
                 next_kick=until, kick_age=t-self.last_kick if self.last_kick is not None else 1000)
        pulse = self.style.get("pulse","normal")
        if any(a*100<=t<b*100 for a,b in self.style.get("boost",[])):
            pulse = "strong"
        gap = t-self.ticks[index-1] if index else 0
        # Enter a single colour transition on a real break after a drum run.
        # Long spaces between isolated impacts are not section changes.
        resting = index>=3 and gap+until>=300 and gap>=45
        rest_color = (resting and self.ticks[index-1]-self.ticks[index-3]<240
                      and not self.style.get("static"))
        sparse = (index<3 or self.ticks[index-1]-self.ticks[index-3]>240)
        f.update(pilot_style=pulse, still=not index or resting or (sparse and self.style.get("static",False)),
                 break_mix=min(1.,max(0.,(gap-65)/400)) if rest_color else 0.)
        if soft:
            self.profile.apply(t,f)
            f["blue_intro"]=t<100*self.blue_intro
            f["smooth_intro"]=t<100*self.smooth_until
            if self.auto and cfg["mode"]=="Авто":
                light_t=self.phrases.apply(t,f) if self.phrases else t
                self.auto.apply(light_t,f)
                if self.phrases and t<self.phrases.intro:
                    f["native_gradient"]=self.gradient_speed
            self.passages.apply(t,f)
            self.layers.apply(t,f)
            f["section_peak"] = self.full and f["kick_age"]<25
        if self.neural and self.neural.dynamics and f.get("direct_fill"):
            self.neural.dynamics.apply(t,f)
            if self.ai_phrases and f.get('ai_section'):
                self.ai_phrases.apply(t,f)
            if self.reactions and f.get('ai_section'):
                self.reactions.apply(t,f,cfg['diversity'])
                if self.stems:
                    stem_light.apply(self.stems,t,f)
                    if cfg.get("color_separation") and self.tone_plan:
                        tone=self.tone_plan.at(t)
                        if tone is not None:
                            f["tone_band"]=tone
                        # Read the already-chosen original reaction plan.
                        # Never modify its rhythm, dynamics or original hue.
                        j=bisect_right(self.reactions.starts,t)-1
                        f["composition_kind"]=self.reactions.plan[j][2] if j>=0 else "still"
                        f["composition_phase"]=f.get("ai_index",0)%2
                    if cfg.get("color_separation") and self.layer_entries:
                        layers,entrances,spectrum=self.layer_entries.sample(t)
                        if layers:
                            f["instrument_layers"]=layers
                            f["instrument_entrances"]=[cue.public() for cue in entrances]
                        if spectrum is not None:
                            f["instrument_spectrum"]=spectrum
                        entry=self.layer_entries.leading(entrances)
                        if entry:
                            f["layer_entry"]=entry
                self.hats.apply(t,f,sparse_transport)
                if self.bass_lights:
                    self.bass_lights.apply(t,f)
                    if self.cues:
                        self.cues.apply(t,f)
                f['pilot_status']=f['pilot_status'].rsplit(' · ',1)[0]+' · '+f['ai_effect']
                if "tone_band" in f:
                    f["pilot_status"]+=" · "+TONE_NAMES[f["tone_band"]]
                if f.get('layer_entry'):
                    f['pilot_status']+=' · Вступление: '+ROLE_NAMES[f['layer_entry']]
            if f.get("native_gradient") and self.base_color:
                if not isinstance(self.base_color,list):
                    f["gradient_variant"]=8+f["ai_index"]%2
                elif self.profile.name=='инди-поп':
                    f["gradient_variant"]=12
                elif self.base_color[0][1]==0:
                    f["gradient_variant"]=13
        if (cfg.get("weak_percussion") is True and self.neural and not self.missing_ai
                and self.stems and f.get("direct_fill")):
            if self.weak_percussion is None:
                self.weak_percussion=WeakPercussion(d,self.neural,self.stems)
            cue=self.weak_percussion.view(t,position)
            if cue:
                f["weak_mix_texture"]=cue
        elif self.weak_percussion is not None:
            self.weak_percussion.reset()
        if (cfg.get("catalog_effect","off")!="off" and self.neural and not self.missing_ai):
            if self.catalog_plan is None:
                self.catalog_plan=CatalogPlan(self.neural,self.stems,self.layer_entries)
            cue=self.catalog_plan.at(t)
            if cue:
                f["catalog_cue"]=cue
        row = d["frames"][t//2]
        if row[3]<145 and not hit:
            return
        _,section,sq = d["sections"][bisect_right(self.boundaries,t)-1]
        if sq>=145:
            f["structure"] = section
        f.update(energy=row[0]/255, centroid=row[1]/255, flux=row[2]/255)
        f["bands"] = [(.5*f["bands"][k]+.5*row[4+k]/255) if row[12+k]>145
                      else f["bands"][k] for k in range(4)]
        chroma = d["chroma"][t//20]
        if chroma[-1]>=135:
            tonic = chroma[-2]%12
            f.update(chroma=[x/255 for x in chroma[:12]],tonic=tonic,
                     key=NOTE_NAMES[tonic]+("m" if chroma[-2]>=12 else ""))
        _,bpm,bq = d["tempo"][t//400]
        j = bisect_right(self.beats,t)
        if self.neural and 0<j<len(self.beats):
            period=self.beats[j]-self.beats[j-1]
            if 20<=period<=200:
                bpm,bq=6000/period,255
        if bq>=135 and j and t-self.beats[j-1]<100:
            f.update(tempo=round(bpm,1),phase=((t-self.beats[j-1])*bpm/6000)%1)
        if hit and f["structure"] in ("quiet","breakdown"):
            f["structure"] = "verse"

    def paint(self,frame,f,cfg,scene):
        """Reuse the live renderer's per-zone luminance and smooth family changes via blue."""
        mapped = f.get("mapped",False)
        self.mix = max(0.,min(1.,self.mix+(.06 if mapped else -.06)))
        if not self.mix:
            self.last = None
            return frame
        if mapped and f.get("still") and f["pilot_style"]!="classic":
            # No cycling through barely different colours on a sustained note.
            # At two percent a single green-channel step is already visible.
            if self.break_start is None:
                self.break_start = self.last or [
                    (0.,.30+.42*i/(len(frame)-1),.70-.42*i/(len(frame)-1))
                    for i in range(len(frame))]
            blend = f["break_mix"]
            blend = blend*blend*(3-2*blend)
            self.last = []
            red_side = sum(c[0] for c in self.break_start)>sum(c[1] for c in self.break_start)
            blue_side = sum(c[2] for c in self.break_start)>.52*len(frame)
            for i,(red,green,blue) in enumerate(self.break_start):
                # One directional sweep. Stagger the channel steps across zones.
                x = i/(len(frame)-1)
                amount = .85+.12*x if blue_side else .04+.10*x
                target = (amount,0.,1-amount) if red_side else (0.,amount,1-amount)
                phase = min(1.,max(0.,1.6*blend-.6*x))
                self.last.append(tuple(a+(b-a)*phase for a,b in zip((red,green,blue),target)))
            self.mix = 1.
        elif mapped:
            self.break_start = None
            self.hot += .06*(f["heat"]-self.hot)
            if f["impact"] and (f["structure"]=="drop" or self.hot>.55):
                self.warm_until = f["time"]+3.
            warm = f["time"]<self.warm_until
            target = -1. if warm and cfg["red"] else 1.
            self.family += max(-.035,min(.035,target-self.family))
            scheme = cfg["palette"]
            span = {"Аналоговая":.54,"Спектр":1.,"Контраст":.95,"Триада":.83}.get(scheme,.84)
            motion = f["position"]*.16
            if scene in ("Зеркало","Дыхание","Волна"):
                motion = -motion
            colors = []
            for j,c in enumerate(frame):
                x = j/(len(frame)-1)
                if scene in ("Зеркало","Волна"):
                    x = abs(2*x-1)
                phase = x*span*math.pi + motion + .17*(f["tonic"] or 0)
                ratio = (.51+.48*math.sin(phase))*abs(self.family)*cfg["saturation"]/100
                colors.append((ratio if self.family<0 else 0.,ratio if self.family>=0 else 0.,1-ratio))
            if self.last:
                colors = [tuple(a+max(-.006,min(.006,.045*(b-a))) for a,b in zip(old,new))
                          for old,new in zip(self.last,colors)]
                colors = [(r if self.family<0 else 0.,g if self.family>=0 else 0.,b)
                          for r,g,b in colors]
            self.last = colors
        rendered = [tuple((1-self.mix)*a+self.mix*b*max(src)/max(dst) for a,b in zip(src,dst))
                for src,dst in zip(frame,self.last)]
        if f.get("ai_section") and f.get("direct_fill"):
            return neural_map.paint(rendered,f,self.base_color)
        elif f.get("part"):
            rendered = self.auto.paint(rendered,f)
        else:
            rendered = paint_layer(paint_passage(rendered,f),f)
        if mapped:
            if cfg["blink"]=="Мягкий ритм" and hasattr(self,"layers"):
                rendered = self.layers.finish(rendered,f)
            if f.get("blue_intro"):
                return [(0.,max(c)*(.24+.22*math.cos(i*.42-f["palette_phase"])),max(c))
                        for i,c in enumerate(rendered)]
            return artist_colors.apply(rendered,self.base_color,f)
        return rendered
