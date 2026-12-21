"""Blend genre priors with half-second observations. No track names or model files."""
from statistics import mean

# Relative percussion emphasis and palette speed
PROFILES={
    "эмбиент":(.30,.42),"пост-рок":(.62,.68),"электроника":(1.08,1.05),
    "инди-поп":(.70,.83),"альтернативный рок":(.78,.86),"рок":(.95,.98),
    "панк-рок":(1.12,1.17),"психоделический рок":(.62,.74),
    "блэк-метал":(.84,.82),"дум-метал":(.82,.60),"сладж-метал":(1.04,.77),
    "ню-метал":(1.12,1.04),"рэп-рок":(1.06,1.),"грув-метал":(1.12,.98),
    "дэт-метал":(1.14,1.15),"метал":(1.04,1.),
    "трэш-метал":(1.13,1.16),"альтернативный метал":(1.,.92),"хеви-метал":(1.,1.),
}
ALIASES=dict(zip(("ambient","post-rock","electro","electronic","indie pop","alternative","rock",
                  "punk rock","black metal","doom metal","sludge metal","nu metal","death metal","metal"),
                 ("эмбиент","пост-рок","электроника","электроника","инди-поп","альтернативный рок","рок",
                  "панк-рок","блэк-метал","дум-метал","сладж-метал","ню-метал","дэт-метал","метал")))


class Profile:
    def __init__(self,genres,tag,data):
        names=[n.strip() for n in genres.split(",") if n.strip() in PROFILES]
        tag=ALIASES.get(tag,tag)
        if tag in PROFILES and (not names or tag not in ("рок","метал")):
            names.append(tag)
        self.name=names[0] if names else "авто"
        drum,speed=map(mean,zip(*(PROFILES[n] for n in names))) if names else (1.,1.)
        details=data.get("details",[])
        self.timeline=[]
        phase=0.
        activity=0.
        for i in range(0,len(details),25):
            window=details[max(0,i-75):i+100]
            hits=sum(max(r[0] for r in window[j:j+10])>=38 for j in range(0,len(window),10))
            activity+=.28*(min(1.,hits/7)-activity)
            self.timeline.append((phase,drum*(.74+.34*activity),activity))
            phase+=.24*speed*(.58+.65*activity)

    def apply(self,t,f):
        if not self.timeline:
            return
        i=min(t//50,len(self.timeline)-1)
        phase,drum,activity=self.timeline[i]
        nxt=self.timeline[min(i+1,len(self.timeline)-1)][0]
        f.update(palette_phase=phase+(nxt-phase)*(t%50/50),genre_drums=drum,
                 genre_profile=self.name,genre_activity=activity)
        f["pilot_status"]+=" · "+self.name+(" / ритм" if activity>.5 else " / мелодия")
