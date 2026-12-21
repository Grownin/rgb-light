"""Offline cues from the two local feature maps. Times in centiseconds."""
from bisect import bisect_right
from math import cos, pi
import colorsys

from pilot_passages import attacks
from pilot_kicks import percentile


def smooth(x):
    x=max(0.,min(1.,x))
    return x*x*(3-2*x)


def envelope(times,t,hold,release):
    i=bisect_right(times,t)
    if not i:
        return 0.
    return 1-smooth((t-times[i-1]-hold)/release)


def spaced(candidates,distance):
    # Stronger attacks win even if a quieter one is a few frames earlier.
    chosen=[]
    for strength,t in sorted(candidates,reverse=True):
        if all(abs(t-u)>=distance for u in chosen):
            chosen.append(t)
    return sorted(chosen)


def close(times,t,radius):
    return bisect_right(times,t+radius)>bisect_right(times,t-radius-1)


class Dynamics:
    def __init__(self,data,score):
        rows=data['frames']
        detail=data['details']
        end=len(rows)*2
        kicks=[t for t,q,_ in score.kicks]
        self.sections=score.m['segments']
        self.starts=score.starts
        self.downbeats=score.downbeats
        self.energy=[]
        self.air=[]
        for col,line in ((0,self.energy),(7,self.air)):
            values=[r[col] for r in rows]
            floor=percentile(values,.10)
            span=max(12,percentile(values,.91)-floor)
            # Centred averaging is safe here, since this is offline audio.
            sums=[0]
            for x in values:
                sums.append(sums[-1]+x)
            for i in range(0,len(values),10):
                a,b=max(0,i-22),min(len(values),i+23)
                line.append(smooth(((sums[b]-sums[a])/(b-a)-floor)/span))

        # ADTOF finds drums but a plucked bass string can be very distinct
        # between kit passages. Include the 62–220 Hz novelty channel.
        bass=[]
        for t,q in attacks(detail,0,end,(4,.87,52)):
            if close(kicks,t,52):
                continue
            i=min(len(detail)-1,t//2+2)
            attack=detail[i][4]
            peak=max(r[5] for r in rows[i:i+9])
            if peak<88 or q<.65 or attack<52:
                continue
            strong=attack>=85 or (attack>=60 and peak>=102)
            if strong or (close(score.beats,t,7) and peak>=110):
                bass.append((attack+.28*peak,t))
        self.bass=spaced(bass,90)
        # Track the sustained part of low notes too. This controls a slow
        # colour swell, not an extra flash.
        self.low=[]
        for i in range(0,len(rows),10):
            band=rows[max(0,i-10):i+11]
            self.low.append(sum(r[5]+.5*r[4] for r in band)/len(band))

        # Local reversals can occur *inside* a single labelled section.
        # Compare before/after means to reject isolated FFT peaks on drones.
        cuts=[]
        v=[r[0] for r in rows]
        for i in range(32,len(v)-25,2):
            t=2*i
            if close(kicks,t,58) or close(self.bass,t,65):
                continue
            pre=sum(v[i-12:i])/12
            if pre<12 or v[i-1]<pre*.7:
                continue
            post=sum(v[i:i+13])/13
            if post>.52*pre or sum(v[i+12:i+24])/12>.72*pre:
                continue
            if sum(v[i-32:i-20])/12>pre*.90:
                continue
            cuts.append(((pre-post)/pre,t))
        self.cuts=spaced(cuts,245)

        # High frequency events change colour rather than retriggering a
        # global flash. Require a hit in the stem AND a local spectral attack.
        bright=[]
        for k in ('cymbal','hat'):
            for t in score.m['drums'][k]:
                i=min(t//2,len(detail)-1)
                strength=max(r[3] for r in detail[max(0,i-2):i+6])
                if strength>=65 and (close(score.m['mix'][k],t,6) or close(score.downbeats,t,8)):
                    bright.append((strength,t))
        self.spark=spaced(bright,90)
        self.gradients=[]
        self.notes=[]
        # Only use autonomous movement in long quiet gaps, never across an
        # arranged transition or an upcoming bass note / energy cut.
        for i,(a,b,label) in enumerate(self.sections):
            if label not in ('intro','outro','break','bridge','inst','solo'):
                continue
            marks=[a]+sorted(t for t in kicks+self.bass+self.cuts if a<t<b)+[b]
            for x,y in zip(marks,marks[1:]):
                if y-x<(620 if label=="break" or (label=="intro" and x<150) else 750):
                    continue
                start=x+72
                stop=y-72
                if max(v[start//2:stop//2],default=0)<10:
                    continue
                # Short, distinct melodic attacks should stay audible in the
                # light instead of disappearing under an autonomous outro.
                notes=[t for t,q in attacks(detail,start,stop,(2,.80,72))
                       if q>=.72 and detail[t//2+2][2]>=52]
                if label in ('outro','bridge','inst') and len(notes)>=4:
                    self.notes.extend(notes)
                else:
                    self.gradients.append((start,stop,18+6*(i%4)))

    def apply(self,t,f):
        i=min(len(self.energy)-1,t//20)
        j=min(i+1,len(self.energy)-1)
        k=t%20/20
        energy=self.energy[i]*(1-k)+self.energy[j]*k
        air=self.air[i]*(1-k)+self.air[j]*k
        rise=self.energy[min(len(self.energy)-1,i+6)]-self.energy[max(0,i-12)]
        floor=self.low[max(0,i-14):i+1]
        pressure=smooth((self.low[i]*(1-k)+self.low[j]*k-min(floor)-8)/28)
        bass=envelope(self.bass,t,17,44)
        if close(self.bass,t,40) or close(self.cuts,t,40):
            f.pop("ai_drum",None)
        cut=envelope(self.cuts,t,24,92)
        shimmer=envelope(self.spark,t,18,58)
        note=envelope(self.notes,t,18,55)
        if note:
            j=bisect_right(self.notes,t)
            note*=smooth((t-self.notes[j-1]+4)/15)
        next_cut=bisect_right(self.cuts,t)
        swell=0.
        if next_cut<len(self.cuts):
            swell=smooth(1-(self.cuts[next_cut]-t)/100)
        index=max(0,bisect_right(self.starts,t)-1)
        down=close(self.downbeats,t-f['kick_age'],8) if f['kick_age']<33 else False
        f.update(ai_power=energy,ai_air=air,ai_pressure=pressure,ai_rise=smooth((rise-.1)/.6),
                 ai_note=note,ai_bass=bass,ai_cut=cut,ai_swell=swell,ai_spark=shimmer,
                 ai_index=index,ai_strong=down)
        effect='Перелив'
        for a,b,speed in self.gradients:
            if a<=t<b:
                f.update(native_gradient=speed,gradient_variant=4+index%4)
                effect='Градиент'
                break
        else:
            if cut: effect='Обрыв'
            elif swell: effect='Волна'
            elif f['kick_age']<33: effect='Сильная доля' if down else 'Бочка'
            elif bass: effect='Бас'
            elif note: effect='Мелодия'
            elif pressure>.65 and f['genre_activity']<.4: effect='Басовая волна'
            elif f.get('ai_drum'): effect='Барабаны'
            elif shimmer: effect='Тарелки'
            elif rise>.35: effect='Нарастание'
        f['ai_effect']=effect
        f['pilot_status']+=' · '+effect
        # Avoid using the radio on a minor colour change immediately before a hit.
        if f['kick_age']>=30 and (0<f['next_kick']<=17 or close(self.bass,t+10,9) or close(self.cuts,t+10,9)):
            f['reserve_bass']=True


def colour(rgb,base,f):
    """Keep an artist hue as an anchor while varying adjacent shades per phrase."""
    if not base:
        return rgb
    level=max(rgb)
    i=f['ai_index']
    phrase=f.get('palette_phase',0.)
    if isinstance(base,list):
        p=(len(base)-1)*(.5-.5*cos(phrase+i*.9))
        j=min(int(p),len(base)-2)
        a,b=base[j:j+2]
        u=p-j
        h=(a[0]+((b[0]-a[0]+.5)%1-.5)*u)%1 if a[1]*b[1] else (a if a[1] else b)[0]
        s=a[1]+(b[1]-a[1])*u
        span=.035
    else:
        h,s,_=base
        span=.127
    age=f['ai_age']
    strength=smooth(min(age,f['ai_left'])/1.15)
    offset=(-.70,.12,.83,-.30,.55,-.88)[i%6]
    h=(h+span*(offset*strength+.35*cos(.8*phrase)+.26*f['ai_rise']-.38*f['ai_pressure']))%1
    sat=s*(1-.40*f['ai_spark']-.12*f['ai_air']-.13*f['ai_rise']-.38*f['ai_note'])
    return colorsys.hsv_to_rgb(h,max(.0,sat),level)


class Phrases:
    """Additional cues in centiseconds. No track IDs or absolute song positions."""
    def __init__(self,data,score,genre):
        self.beats=score.beats
        self.metal=genre.endswith('метал')
        self.nu=genre=='ню-метал'
        self.electro=genre=='электроника'
        self.fills=[]
        self.gaps=[]
        self.leads=[]
        self.entries=[]
        self.notes=[]
        rows=data['frames']
        end=2*len(rows)
        kicks=[t for t,_,_ in score.kicks]

        def mean(a,b,col):
            window=rows[max(0,a//2):max(0,b//2)]
            return sum(r[col] for r in window)/max(1,len(window))

        # A run of toms often sits between two kicks. Bring its strongest
        # attack into the same scheduler so it cannot double-trigger a kick.
        if self.metal:
            toms=score.m['drums']['tom']
            candidates=[]
            for t in toms:
                if not close(score.m['mix']['tom'],t,5) or close(kicks,t,39):
                    continue
                if not (close(toms,t-29,21) or close(toms,t+29,21)):
                    continue
                peak=max((r[0] for r in rows[max(0,t//2-1):t//2+6]),default=0)
                if peak>max(18,1.32*mean(t-300,t,0)):
                    candidates.append((peak,t))
            self.fills=spaced(candidates,60)

        for a,b,label in score.m['segments']:
            if a>=b:
                continue
            if self.metal and a>=100 and (label=='chorus' or
                               mean(a-95,a,0)<.65*mean(a,a+100,0)):
                self.entries.append(a)
            if self.electro and label in ('solo','break'):
                # A persistent change in upper-band balance can be a new
                # layer even when the structure label stays the same.
                changes=[]
                for t in range(a,b-150,20):
                    before=[mean(t-200,t,c) for c in (5,6,7)]
                    after=[mean(t,t+180,c) for c in (5,6,7)]
                    if after[2]<52 or after[1]<68:
                        continue
                    delta=[y-x for x,y in zip(before,after)]
                    size=max(delta)-min(delta)
                    if size>20:
                        changes.append((size,t))
                for t in spaced(changes,760):
                    self.leads.append((t,min(b,t+1350)))

        for a,b in zip(kicks,kicks[1:]+[end]):
            if b-a<175 or (b==end and self.metal):
                continue
            pre=mean(a-180,a,0)
            low=mean(a-180,a,5)
            if pre<25:
                continue
            stop=min(b,a+550)
            trough=min(mean(t,t+50,0) for t in range(a+50,stop-49,10))
            thin=mean(a+80,stop,5)<.64*low
            if trough>.65*pre and not thin:
                continue
            if self.metal and b-a>600:
                continue
            # End the quiet pattern at the first new section in a long gap.
            edge=next((t for t in score.starts if a+250<t<b),b)
            sparse=self.electro and edge<end and edge-a>800 and mean(a+150,edge,0)<.31*pre
            self.gaps.append((a,edge,sparse))
            if self.electro:
                self.notes.extend(t for t,q in attacks(data['details'],a+50,edge,(2,.78,52))
                                  if q>.57)
        self.contrast=SectionContrast(rows,score.m["segments"],mean,self)
        self.leads.sort()
        self.leads=[(a,min(b,c)) for (a,b),(c,_) in
                    zip(self.leads,self.leads[1:]+[(end,end)])]

    def apply(self,t,f):
        f['ai_expressive']=True
        f['ai_metal']=self.metal
        f['ai_nu']=self.nu
        i=f['ai_index']
        age=f['ai_age']
        left=f['ai_left']
        strength=smooth(min(age,left)/1.5)
        if self.metal:
            hue=(.76,.91,.63,.79,.55,.69)[i%6]
            if self.nu:
                hue=(.58,.49,.67,.39,.54,.72)[i%6]
            f['ai_tint']=(hue,.93,.84*strength)
            if not self.nu:
                # Colour phrasing follows the beat grid without adding pulses.
                beat=bisect_right(self.beats,t)
                if 0<beat<len(self.beats):
                    x,y=self.beats[beat-1:beat+1]
                    phase=beat-1+(t-x)/max(1,y-x)
                    f['ai_tint']=(hue+.095*cos(phase*pi/4),.96,.91*strength)
            if t-f['kick_age'] in self.fills and f['kick_age']<35:
                f.update(ai_fill=True,ai_effect='Томы')
            if age<2.8 and round(t-100*age) in self.entries:
                f.update(ai_entry=1-smooth(age/2.8),ai_effect='Вступление')
            if self.nu:
                for start,_,_ in self.gaps:
                    if 0<start-t<=365:
                        ramp=smooth(1-(start-t)/365)
                        f.update(ai_tint=(.48,.92,ramp),ai_build=ramp,ai_effect='Разгон')
                        break
        else:
            for a,b in self.leads:
                if a<=t<b:
                    mix=smooth(min(t-a,b-t)/120)
                    hue=(.54 if i%2 else .84)+.065*cos((t-a)/89)
                    f.update(ai_tint=(hue,.88,.95*mix),ai_effect='Верхний слой')
            if f['ai_section']=='chorus' and age<10:
                f['ai_tint']=(.83,.78,.92*strength*smooth((10-age)/2))
            # Use a software colour sweep on long breaks. A native scene
            # cannot follow the melody or fade its brightness on exit.
            if f['ai_section']=='break' and age+left>10:
                f.pop('native_gradient',None)
                f.update(ai_tint=(.68+.14*cos(age*.78),.86,strength),
                         ai_effect='Перелив паузы')
        for a,b,sparse in self.gaps:
            if not a<=t<b:
                continue
            f.pop('native_gradient',None)
            u=t-a
            remaining=b-t
            if sparse and 125<=u and remaining>95:
                f.update(stride=3,ai_sparse=True,ai_effect='Каждый третий')
                break
            # Do not start brightening a second before a quiet gap ends.
            release=self.contrast.release.get(a,95)
            if self.electro and 360<=b-a<=600:
                # Full blackout for short, sustained electronic drops.
                f.pop('reserve_bass',None)
                if remaining>98:
                    f.update(ai_gap=1.,ai_fade=1-smooth((u-22)/78),ai_effect='Занавес')
                else:
                    f.update(ai_gap=1.,ai_relight=smooth((98-remaining)/98),ai_effect='Рассвет')
                break
            depth=smooth((u-12)/100)*smooth(remaining/release)
            if a in self.contrast.deep:
                depth=smooth((u-75)/69)*1.46
                f['ai_blackout']=True
            elif a in self.contrast.final_gaps:
                depth=1.15*smooth(u/205)*smooth(remaining/180)
            elif self.electro and b-a<800:
                depth*=1.13
            note=envelope(self.notes,t,15,54)*depth
            if note:
                note*=smooth((t-self.notes[bisect_right(self.notes,t)-1]+3)/17)
            if sparse:
                note=0.
            elif a in self.contrast.final_gaps:
                note*=smooth((u-300)/175)*.66
            if b-a>800 and f['ai_section']=='break':
                # Restore colour motion well before the rhythm returns.
                recovery=smooth((u-180)/360)
                depth*=1-.90*recovery
                f['ai_return']=recovery*smooth(remaining/165)
                note*=.55
            f.update(ai_gap=depth,ai_note=note,ai_effect='Мелодия' if note else
                     'Перелив паузы' if f.get('ai_return',0.)>.5 else 'Спад')
            if self.electro and (b-a<=800 or f["ai_section"]!="break"):
                # At one RGB unit a near-magenta hue rounds to pure red.
                # Keep blue dominant through the entire quiet tail.
                f['ai_tint']=(.60+.044*cos(u/101),.94-.35*note,min(1.,depth))
                f['ai_cool_tail']=depth>.55
            elif self.nu:
                f['ai_tint']=(.48,.92,1-smooth(u/120))
                f['ai_build']=0.
            break
        self.contrast.apply(t,f)



class SectionContrast:
    """Compare sustained energy and band balance within a single recording."""
    def __init__(self,rows,segments,mean,phrases):
        self.scenes={}
        self.valleys=[]
        self.returns=[]
        self.deep=set()
        self.pink=set()
        self.final_gaps=set()
        self.release={}
        # Quantiles of one-second means reject both isolated cymbals and
        # differences in mastering level between albums.
        cols=(0,5,6,7)
        end=2*len(rows)
        ref=[max(12,percentile([mean(t,t+100,c) for t in range(0,max(1,end-99),100)],.90))
             for c in cols]
        self.ref=ref
        for a,b,sparse in phrases.gaps:
            if sparse:
                self.pink.add(b)
            if b>=end-2:
                continue
            pre=mean(a-180,a,0)
            if b-a<=800:
                # Start the fade-in only on sustained recovery. A lone hat
                # or a surviving vocal should not restore the full strip.
                low=mean(a-180,a,5)
                self.release[a]=16
                for t in range(b-100,b-15,8):
                    if (mean(t,b,0)>.78*pre and mean(t,b,5)>.76*low
                            and mean(t,t+16,0)>.69*pre):
                        self.release[a]=b-t
                        break
            if phrases.metal and min(mean(t,t+36,0) for t in range(a+50,b-35,10))<.23*pre:
                self.deep.add(a)
            if phrases.metal and mean(b,b+120,0)>.8*pre:
                self.returns.append(b)
            if phrases.electro and b-a>800 and mean(b,b+180,0)<.5*pre and not sparse:
                self.final_gaps.add(a)

        prev=None
        for i,(a,b,label) in enumerate(segments):
            if b-a<300:
                continue
            # Look at the entrance separately so a loud four-bar passage
            # is not diluted by the rest of the section.
            def profile(x,y):
                return [mean(x,y,c)/r for c,r in zip(cols,ref)]
            section=profile(a,b)
            opening=profile(a,min(b,a+420))
            e,low,mid,hi=opening
            kind=None
            if phrases.electro:
                if label=='intro' and a in self.pink:
                    kind='Розовая волна'
                elif label=='break' and section[3]>.55 and section[1]<.52 and section[2]<.85:
                    kind='Спектр'
                elif label=='solo' and min(e,mid,hi)>.93 and section[3]>.90:
                    kind='Кульминация'
                elif prev and label=='chorus' and hi<.85*prev[3] and e>.72:
                    kind='Полутон'
                elif label=='inst' and min(e,low,mid)>.75 and section[3]>.62:
                    kind='Движение'
                # A bass line can fall away for bars with the kit still playing.
                if prev and prev[1]>.75 and low<.62*prev[1] and e<.86*prev[0] and mid>.65:
                    for t in range(a+160,b-60,10):
                        if mean(t,t+65,5)>.78*prev[1]*ref[1] and mean(t,t+65,0)>.8*prev[0]*ref[0]:
                            self.valleys.append((a,t))
                            break
            elif label in ('chorus','solo') and min(e,low,mid,hi)>.84 and (e+low+mid+hi)/4>.925:
                kind='Кульминация'
            if kind:
                self.scenes[i]=(kind,hi)
            prev=section

    def apply(self,t,f):
        if f.get('ai_sparse'):
            return
        i=f['ai_index']
        age,left=f['ai_age'],f['ai_left']
        kind,hi=self.scenes.get(i,(None,0.))
        if 'ai_gap' not in f:
            mix=smooth(min(age/.85,left/1.2))
            if kind=='Розовая волна':
                f.update(ai_tint=(.91+.035*cos(age),.94,mix),gradient_variant=10)
            elif kind=='Спектр' and left<8:
                # Spatial motion during the exposed upper part, handed back
                # before drums resume. No repeated full-strip uploads.
                if 1.1<left<7:
                    f.update(native_gradient=32,gradient_variant=11)
                f.update(ai_tint=(.66+.14*cos(age*1.5),.94,mix),ai_lift=.30*mix)
            elif kind=='Кульминация':
                hold=smooth((8-age)/2) if f['ai_metal'] and not f['ai_nu'] else 1.
                mix*=hold
                if mix:
                    if f['ai_metal']:
                        hue=.93 if i%2 else .78
                    else:
                        hue=.95 if hi>1.08 else .53
                    f.update(ai_tint=(hue+.047*cos(age*1.42),.98,mix),
                             ai_crest=mix,ai_lift=.21*mix)
            elif kind=='Движение':
                f.update(ai_tint=(.61+.095*cos(age*1.18),.96,mix),ai_lift=.13*mix)
            elif kind=='Полутон':
                f.update(ai_tint=(.74+.037*cos(age*.53),.84,mix),ai_relax=.24*mix)
            if kind and mix and (kind!='Спектр' or left<8):
                f['ai_effect']=kind
        for a,b in self.valleys:
            if a<=t<b:
                blend=smooth((t-a)/88)*smooth((b-t)/27)
                f.update(ai_relax=.43*blend,ai_tint=(.54,.95,blend),ai_effect='Спад баса')
                # A static lattice costs one upload. Do not retransmit on
                # every remaining drum hit while the bass is absent.
                if b-a>=400 and a+58<=t<b-50:
                    f.pop('native_gradient',None)
                    f.pop('reserve_bass',None)
                    f.update(stride=2,ai_lattice=True)
        j=bisect_right(self.returns,t)
        if j and t-self.returns[j-1]<480:
            u=(t-self.returns[j-1])/100
            weight=smooth((4.8-u)/1.45)
            f.update(ai_lift=.25*weight,ai_crest=weight,ai_effect='Возврат',
                     ai_tint=(.90+.065*cos(u*1.8),.99,weight))
