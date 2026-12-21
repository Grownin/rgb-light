"""Match repeated opening figures and find supported accents on a feature map."""
from bisect import bisect_right
from math import sqrt
from pilot_passages import attacks


def normalized(rows):
    result=[]
    for col in zip(*rows):
        avg=sum(col)/len(col)
        values=[v-avg for v in col]
        norm=sqrt(sum(v*v for v in values))
        if norm>1:
            result.append([v/norm for v in values])
        else:
            result.append([0.]*len(values))
    return result


def similarity(x,y):
    return sum(sum(i*j for i,j in zip(a,b)) for a,b in zip(x,y))/len(x)


def repeats(data):
    # Search for 2.5–5 s recurrences over several cycles, so that an isolated
    # pair of attacks doesn't set a clock running for the rest of the song.
    rows=[(r[5],r[2],v[4],v[2],v[3]) for r,v in zip(data["frames"],data["details"])]
    start=next((i for i,r in enumerate(rows) if r[0]>30 and max(r[2:])>14),0)
    length=min(480,len(rows)-start-250)
    if length<260:
        return 0,[]
    ref=normalized(rows[start:start+length])
    score,lag=max((similarity(ref,normalized(rows[start+k:start+k+length])),k)
                  for k in range(125,251))
    if score<.43:
        return 0,[]
    # Use the second cycle as the query, avoiding initial silence. Search
    # non-adjacent returns too, without assuming a fixed offset or tempo.
    width=lag//2
    ref=normalized(rows[start+lag:start+lag+2*width:2])
    candidates=[]
    for i in range(0,len(rows)-2*width,2):
        sim=similarity(ref,normalized(rows[i:i+2*width:2]))
        if sim>.43:
            candidates.append((sim,i))
    selected=[]
    for sim,i in sorted(candidates,reverse=True):
        if all(abs(i-j)>.78*lag for j in selected):
            selected.append(i)
    return lag*2,sorted(max(0,i*2-4) for i in selected)


def bass_entries(data,end):
    """Strong separated low-note attacks, including notes above the kick band."""
    rows=data["frames"]
    detail=data["details"]
    candidates=[]
    for t,q in attacks(detail,0,end,(4,.87,40)):
        i=t//2+2
        strength=detail[i][4]
        bass=max(row[5] for row in rows[i:i+9])
        if strength>=70 and bass>=95:
            candidates.append((strength+.3*bass,t))
    selected=[]
    for score,t in sorted(candidates,reverse=True):
        if all(abs(t-old)>=138 for old in selected):
            selected.append(t)
    return sorted(selected)


def sparse_drums(data,hits,high_floor=100,grid=None):
    """Keep separated, on-grid transients when percussion is sparse."""
    detail=data["details"]
    chosen=[]
    for t in hits:
        local=hits[bisect_right(hits,t-520):bisect_right(hits,t+520)]
        gaps=[b-a for a,b in zip(local,local[1:]) if 36<=b-a<=70]
        if len(gaps)<4:
            continue
        period=grid or sorted(gaps)[len(gaps)//2]
        support=sum(abs((k-t)-round((k-t)/period)*period)<=6 for k in local if k!=t)
        i=t//2+2
        low=max(x[0] for x in detail[max(0,i-3):i+4])
        high=detail[i][3]
        if support<4 or (low<38 and high<high_floor):
            continue
        chosen.append((low+.6*high+support*2,t))
    result=[]
    for score,t in sorted(chosen,reverse=True):
        if all(abs(t-old)>=74 for old in result):
            result.append(t)
    return sorted(result)


class Phrases:
    def __init__(self,data,texture,end):
        self.period,self.matches=repeats(data)
        # The first sustained entry after two full phrases ends the intro.
        self.intro=min(end,next((t for t in texture.entries if t>=max(600,2*self.period)),end))
        self.bass=[t for t in bass_entries(data,end) if t>=self.intro]
        self.end=end
        self.accents=sparse_drums(data,texture.hits)
        # Once bass attacks form a pattern, space uploads until the kit is dense.
        low=attacks(data["details"],end,len(data["details"])*2,(0,.75,34))
        kicks=[t for t,q in low if data["details"][t//2+2][0]>=32]
        self.start=next((t for t,u in zip(kicks,kicks[4:]) if u-t<340),self.end+len(data["frames"])*2)
        self.stop=next((t for t,dense in zip(texture.hits,texture.dense)
                        if t>=self.start and dense),len(data["frames"])*2)

        # A thinning kick line can leave only the high percussion for bars.
        # Detect the end of the last cluster, ignoring isolated low notes.
        clusters=[v for u,v in zip(kicks,kicks[2:]) if self.start<=u<v<self.stop and v-u<200]
        self.treble=[]
        self.treble_start=self.stop
        self.treble_end=self.stop
        if clusters and self.stop-clusters[-1]>=600:
            self.treble_start=clusters[-1]+60
            self.treble_end=next((u for u,v in zip(kicks,kicks[2:]) if u>=self.stop and v-u<200),self.stop)
            high=attacks(data["details"],self.treble_start,self.treble_end,(3,.70,36))
            gaps=[b-a for (a,_),(b,_) in zip(high,high[1:]) if 36<=b-a<=65]
            grid=sorted(gaps)[len(gaps)//2] if gaps else None
            notes=sparse_drums(data,[t for t,q in high],high_floor=76,grid=grid)
            self.treble=[t for t in notes if t+55<=self.treble_end]

    def apply(self,t,f):
        n=bisect_right(self.matches,t)
        if self.period:
            f.update(phrase=n,phrase_seconds=self.period/100)
        if t<self.intro:
            # Keep the first phrase's original colours on initial playback.
            count=bisect_right(self.matches,min(t,self.intro-100))
            f["gradient_variant"]=4+max(0,count-1)%4
        elif t<self.end:
            j=bisect_right(self.bass,t)
            f.update(direct_fill=True,bass_age=t-self.bass[j-1] if j else 1000,
                     reserve_bass=j<len(self.bass) and self.bass[j]-t<=20)
        elif self.treble and self.treble_start<=t<self.treble_end:
            j=bisect_right(self.treble,t)
            f.update(direct_fill=True,treble_age=t-self.treble[j-1] if j else 1000,
                     reserve_bass=j<len(self.treble) and self.treble[j]-t<=20)
        elif self.start<=t<self.stop:
            # The controller briefly blanks on every bulk update. Sample the
            # moving gradient once per accepted hit instead of between hits.
            k=bisect_right(self.accents,t)
            stamp=max(self.start,self.accents[k-1] if k else 0)
            f["accent_tick"]=stamp
            return stamp+8
        return t
