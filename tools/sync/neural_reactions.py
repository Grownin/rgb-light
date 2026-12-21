"""Feature-driven variations for AI playback. No ML runtime in the player."""
from bisect import bisect_right
from math import cos, pi

from neural_dynamics import smooth
from pilot_kicks import percentile
from pilot_layers import paint_layer


class Reactions:
    def __init__(self,data,score,genre):
        rows=data['frames']
        detail=data['details']
        self.beats=score.beats
        self.gentle=genre in ('инди-поп','эмбиент','пост-рок')
        self.heavy=genre.endswith('метал')
        self.motion=[]
        self.fast_metal=genre in ('дэт-метал','грув-метал','трэш-метал','блэк-метал')
        self.rolls=[t for t,q,c in score.kicks if q>=200]
        self.snares=[t for t,k in score.accents if k=='snare' and
                     max((r[3] for r in detail[max(0,t//2-2):t//2+5]),default=0)>=75]
        self.weak={}
        # Centroid, flux, sub attack, tonal attack and treble attack. Compare
        # to this recording, not a common threshold across different masters.
        features=[]
        for j in range(0,len(rows),10):
            a,b=max(0,j-12),j+13
            r=rows[a:b]
            d=detail[a:b]
            features.append([sum(x[k] for x in r)/len(r) for k in (1,2)]
                            +[max(x[k] for x in d) for k in (1,2,3)])
        bounds=[(percentile(v,.18),percentile(v,.90)) for v in zip(*features)]
        for values in features:
            self.motion.append(tuple(smooth((v-lo)/max(12,hi-lo)) for v,(lo,hi) in zip(values,bounds)))
        for t,q,_ in score.kicks:
            if q<200:
                window=detail[max(0,t//2-2):t//2+5]
                strength=max((r[0] for r in window),default=0)
                self.weak[t]=.26+.49*smooth((strength-22)/70)

        # Plan at section boundaries and then on bar lines. Default to a
        # single phrase when downbeats are missing. Seeking is deterministic.
        self.plan=[]
        previous=None
        chord=None
        for start,end,label in score.m['segments']:
            marks=[start]
            for bar in score.downbeats:
                if bar-marks[-1]>=720 and end-bar>=460:
                    marks.append(bar)
            for a,b in zip(marks,marks[1:]+[end]):
                chunk=self.motion[a//20:b//20]
                if not chunk:
                    continue
                tone,flux,sub,mel,air=[sum(v)/len(v) for v in zip(*chunk)]
                chroma=[row for row in data.get('chroma',[])[a//20:b//20] if row[-1]>=135]
                change=0.
                if len(chroma)>=max(4,len(chunk)//3):
                    notes=[sum(row[k] for row in chroma) for k in range(12)]
                    total=sum(notes)
                    if total:
                        current=[n/total for n in notes]
                        if chord:
                            change=.5*sum(abs(x-y) for x,y in zip(current,chord))
                        chord=current
                else:
                    chord=None
                rate=100*(bisect_right(self.beats,b)-bisect_right(self.beats,a))/(b-a)
                if label in ('start','end','silence'):
                    kind='still'
                elif label in ('outro','bridge') or flux<.16:
                    kind='orbit' if sub>.35 else 'afterglow'
                elif change>.36 and mel>.26:
                    kind='keys'
                elif air>.55 and tone>.5:
                    kind='metal'
                elif sub>.5 and flux>.36:
                    kind='riff'
                elif label in ('solo','chorus'):
                    kind='lift'
                elif mel>.4:
                    kind='waves'
                else:
                    kind='undertow'
                if kind==previous and kind!='still':
                    kind='waves' if kind!='waves' else 'orbit'
                previous=kind
                self.plan.append((a,b,kind,change,rate))
        self.starts=[p[0] for p in self.plan]

    def apply(self,t,f,diversity):
        if not self.plan or f.get('ai_sparse') or f.get('ai_lattice'):
            return
        tick=t-f['kick_age']
        if self.gentle:
            f['ai_hit_gain']=.75
        if tick in self.weak:
            f['ai_hit_gain']=self.weak[tick]
        if self.fast_metal and not f.get('native_gradient') and 'ai_gap' not in f:
            j=bisect_right(self.snares,t)
            if j and t-self.snares[j-1]<36:
                u=t-self.snares[j-1]
                if f['kick_age']-u>=40 and f['next_kick']+u>=40:
                    q=1-smooth((u-9)/27)
                    f.update(ai_snare=q,ai_tint=(.58,.23,q),ai_effect='Малый барабан')
                    if u<14:
                        f.pop('reserve_bass',None)
                    return
            # Fast double kicks are too close for additional full flashes.
            # Follow the roll in colour while leaving the global gate intact.
            j=bisect_right(self.rolls,t)
            if j>=4 and t-self.rolls[j-4]<90:
                hue=.08+.055*cos(pi*j/4)
                f.update(ai_tint=(hue,.95,.91),ai_effect='Двойная бочка')
                return
        if ('ai_gap' in f or 'ai_crest' in f or 'ai_relax' in f or
                f.get('ai_fill') or f.get('ai_entry') or f.get('native_gradient') or
                f.get('ai_effect') in ('Верхний слой','Розовая волна','Спектр','Разгон','Перелив паузы')):
            return
        idx=bisect_right(self.starts,t)-1
        a,b,kind,change,rate=self.plan[idx]
        if idx<0 or t>=b or kind=='still' or diversity<=0:
            return
        i=min(t//20,len(self.motion)-1)
        u=smooth(t%20/20)
        tone,flux,sub,mel,air=[x+(y-x)*u for x,y in
                              zip(self.motion[i],self.motion[min(i+1,len(self.motion)-1)])]
        blend=smooth(min(t-a,b-t)/108)*diversity/100
        age=(t-a)/100
        phase=age*min(.38,max(.09,rate/8))
        if change>.53 and kind=='keys':
            # Rotate a pair of neighbouring hues across the new harmony.
            f.update(ai_tint=(.71+.115*cos(phase*pi),.94,blend),ai_effect='Призма')
            return
        if kind=='undertow' and rate>1.3 and not self.heavy:
            # Sweep towards the dominant band without extra brightness hits.
            f.update(ai_tint=(.54+.086*(tone-sub),.91,blend),
                     ai_motion=.13*blend*(tone+sub-1),ai_effect='Весы')
            return
        # The controller flickers on repeated zone uploads. Sample a moving
        # point from the legacy layer for its hue and envelope, then use a
        # single direct fill. Only a real scheduled hit may cause a sharp dip.
        x=.5-.5*cos(phase*pi)
        detail={'metal':air,'riff':sub,'keys':mel}.get(kind,flux)
        params=dict(layer=kind,layer_age=age,layer_end=(b-t)/100,progress=(t-a)/(b-a),
                    detail=detail,detail_number=idx,swell=mel,kick_age=f['kick_age'],
                    genre_drums=f.get('genre_drums',1.),breath_tail=True)
        left,right=paint_layer([(0.,0.,1.)]*2,params)
        color=tuple(v+(w-v)*x for v,w in zip(left,right))
        level=max(color)
        if level<.01:
            return
        # Let the tonal and treble envelopes change the colour even when
        # the original layer encoded the event through intensity alone.
        amount=(.41+.22*change+.16*tone+.19*detail)*blend
        if self.heavy:
            amount*=.74
        f['ai_overlay']=(tuple(c/level for c in color),amount)
        # Brightness follows only slow layers. Busy treble changes saturation.
        if kind in ('orbit','afterglow','waves','undertow'):
            f['ai_motion']=blend*(level-.55)*.42
        if f['ai_effect'] in ('Перелив','Нарастание','Басовая волна','Тарелки','Мелодия'):
            f['ai_effect']=LABELS[kind]


LABELS={'orbit':'Орбита','afterglow':'Послесвечение','waves':'Волна',
        'undertow':'Прилив','keys':'Клавиши','metal':'Блеск тарелок',
        'riff':'Рифф','lift':'Подъём'}


class HatPairs:
    """Alternate physical pairs on confirmed hats in gaps between global hits."""
    def __init__(self,score,ticks,end,genre):
        self.spans=[]
        self.active=None
        metal=genre.endswith('метал')
        self.color=(.33,.0,.52) if metal else (0.,.31,.48)
        mix=score.m['mix']['hat']
        hits=[]
        for t in score.m['drums']['hat']:
            j=bisect_right(mix,t+5)
            if j and mix[j-1]>=t-5:
                hits.append(t)
        bounds=[0,*ticks,end]
        for a,b in zip(bounds,bounds[1:]):
            if b-a<400:
                continue
            group=[]
            for t in hits[bisect_right(hits,a+(40 if a else 0)):bisect_right(hits,b-45)]+[b+200]:
                if group and t-group[-1]>110:
                    if len(group)>=5 and group[-1]-group[0]>=170:
                        self.spans.append((a+36 if a else 0,group,min(b-32,group[-1]+56)))
                    group=[]
                group.append(t)

    def apply(self,t,f,transfer):
        if 'ai_gap' in f or f.get('ai_lattice'):
            return
        # A 200-LED drawing occupies the radio longer than a direct fill.
        # Sample actual hats at a safe interval, never a free-running timer.
        lead=round(100*min(1.4,transfer or .55))
        for earliest,hits,end in self.spans:
            if not earliest<=t<end or t<hits[0]-140:
                continue
            if self.active is not hits:
                if t+lead<hits[0]:
                    continue
                self.active=hits
                self.lead=lead
                self.chosen=[]
                # Lock the spacing for this phrase to avoid phase reversals
                # from millisecond-scale radio jitter.
                for hit in hits:
                    if hit>=end-18:
                        break
                    if hit>=earliest+lead-10 or earliest==0:
                        if not self.chosen or hit-self.chosen[-1]>=max(42,lead+9):
                            self.chosen.append(hit)
            phase=bisect_right(self.chosen,t+self.lead)-1
            if phase<0:
                return
            f.pop('native_gradient',None)
            f.pop('reserve_bass',None)
            f.update(ai_pair=phase%2,ai_pair_color=self.color,ai_effect='Хай-хэт · 2 через 2')
            return


class BassLights:
    """Advance a short trail only on isolated attacks in the bass stem."""
    def __init__(self,rows,ticks):
        self.hits=[]
        self.values=[]
        for i,(_,low,kit,melody,attack,*_) in enumerate(rows):
            if attack<76 or low<70 or kit>24 or melody<110:
                continue
            t=2*i
            j=bisect_right(ticks,t)
            if (j and t-ticks[j-1]<130) or (j<len(ticks) and ticks[j]-t<185):
                continue
            if self.hits and t-self.hits[-1]<65:
                continue
            if attack<max(r[4] for r in rows[max(0,i-10):i+17]):
                continue
            self.hits.append(t)
            self.values.append(attack)

    def apply(self,t,f):
        if any(k in f for k in ('ai_pair','ai_gap','ai_lattice','native_gradient','ai_sparse')):
            return
        # A drawing with only a few contiguous runs needs one short upload.
        j=bisect_right(self.hits,t+14)-1
        if f.get("ai_section") in ("intro","outro","start","end","silence") or j<0 or t-self.hits[j]>116 or f['next_kick']<48:
            return
        if self.values[j]<120 and (not j or self.hits[j]-self.hits[j-1]>200):
            return
        step=min(2,(t+14-self.hits[j])//38)
        f.update(ai_trail=((j*3+step)%12,self.values[j],step),
                 ai_effect='Блуждающий бас')
        f.pop('reserve_bass',None)


def trail_pixels(trail):
    head,attack,step=trail
    # Three small lights travel together. Keep the blue ground lit.
    pixels=[(0.,0.,.26)]*200
    for start in (0,67,134):
        center=(start+head*17)%200
        for distance in range(-11,4):
            level=(.95-.12*step)*(.62+.38*attack/255)
            if distance<-3:
                level*=.56
            pixels[(center+distance)%200]=(0.,level,.84*level)
    return pixels


class ArrangementCues:
    """Resolve conflicts between vocal phrases, kit events and spatial patterns."""
    def __init__(self,rows,score,genre):
        self.rock=genre.endswith('рок')
        self.metal=genre.endswith('метал')
        self.cymbals=score.m['drums']['cymbal']
        self.voice=[]
        self.entries=[]
        quiet=100
        active=False
        for i,row in enumerate(rows):
            if row[0]>=80:
                if not active and quiet>=55 and i>=55:
                    self.entries.append(i*2)
                active=True
                quiet=0
            elif row[0]<55:
                quiet+=1
                if quiet>=68:
                    active=False
            self.voice.append(active)
        self.peaks=set()
        for i,(a,b,label) in enumerate(score.m['segments']):
            if not self.rock or label!='chorus' or a<400:
                continue
            def brightness(chunk):
                return sum(r[2]+r[3]+r[6] for r in chunk)/max(1,len(chunk))
            k=a//2
            if max((r[2] for r in rows[k:k+180]),default=0)>35 and brightness(rows[k:k+180])>1.03*brightness(rows[k-180:k]):
                self.peaks.add(i)

    def apply(self,t,f):
        voice=self.voice[min(t//2,len(self.voice)-1)]
        if f.get('ai_lattice') and min(f['kick_age'],f['next_kick'])<130:
            f.pop('ai_lattice')
            f.pop('stride',None)
            f['ai_relax']=.23
            f['ai_hit_gain']=1.15
        if 'ai_gap' in f or f.get('ai_sparse'):
            return
        if voice:
            if 'ai_pair' in f:
                f['ai_effect']='Вокал · тарелки'
                f['ai_sheen']=True
            elif 'ai_trail' in f:
                f['ai_effect']='Вокал · бас'
            f.pop('ai_pair',None)
            f.pop('ai_trail',None)
            if self.rock and f['ai_section']!='bridge' and f['kick_age']>90 and f['next_kick']>90:
                f['ai_smooth_voice']=True
            j=bisect_right(self.entries,t)
            if j:
                age=(t-self.entries[j-1])/100
                if age<5:
                    f.update(ai_tint=(.81,.78,.62*smooth(age/1.7)*smooth((5-age)/2)),
                             ai_effect='Вход вокала')
        if self.rock and f['ai_section']=='bridge' and f['stem_low']>.35:
            f['ai_bass']=max(f['ai_bass'],.59*f['bass_attack'])
        if f['ai_index'] in self.peaks:
            mix=smooth(min(f['ai_age'],f['ai_left'])/1.1)
            f.update(ai_tint=(.55,.96,mix),ai_crest=mix,ai_lift=.2*mix,ai_effect='Подъём припева')
        if self.metal and f['ai_section']=='break' and not voice and min(f['kick_age'],f['next_kick'])>95:
            j=bisect_right(self.cymbals,t+55)
            if j>=3 and t-self.cymbals[j-3]<150 and self.cymbals[j-1]>t-60:
                f.pop('native_gradient',None)
                f.update(ai_omit=((j//2)%3),ai_riff_phase=j//2,ai_effect='Тарелки · 1 из 3')
        if f.get('ai_crest',0.)>.6 and f['kick_age']<22 and f.get('next_kick',0)>18 and f.get('ai_strong') and not f.get('ai_smooth_voice'):
            f.update(ai_fifth=((t-f['kick_age'])//40)%5,ai_effect='Акцент · 20%')
