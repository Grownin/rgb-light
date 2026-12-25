"""Blend genre priors with half-second observations. No track names or model files."""
from statistics import mean
import re
import unicodedata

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


# Additional metadata priors only. The original C structural name and
# palette/drum timeline are frozen separately, because a new genre name can
# trigger whole additional C phrases in Pilot.select. New priors belong to
# the optional composer, never to the protected C event schedule.
OPTIONAL_PROFILES=PROFILES|{
    "хип-хоп":(1.08,.80), "инди":(.80,.87),"инди-рок":(.90,.94),
    "поп":(.76,.87),"гитарный поп":(.83,.89),
    "хард-рок":(1.03,.98),"нойз-рок":(1.02,.94),
    "нью-вейв":(.95,1.03),"пауэр-метал":(1.03,1.07),
}
# Conservative explicit aliases, no substring, artist inference, or genre
# guessing from video categories. A whole-token multi-style alias returns
# distinct named priors rather than pretending there is one actual genre.
EXTRA_ALIASES={
    "hip-hop/rap":("хип-хоп",),"hip hop/rap":("хип-хоп",),
    "hip-hop":("хип-хоп",),"hip hop":("хип-хоп",),"rap":("хип-хоп",),"рэп":("хип-хоп",),
    "électronique":("электроника",),"electronique":("электроника",),"электронная музыка":("электроника",),
    "indie":("инди",),"indie rock":("инди-рок",),"pop":("поп",),"guitar pop":("гитарный поп",),
    "hard rock":("хард-рок",),"noise rock":("нойз-рок",),"new wave":("нью-вейв",),
    "металл":("метал",),"power metal":("пауэр-метал",),"alternative metal":("альтернативный метал",),
    "nu/alternative metal":("ню-метал","альтернативный метал"),
    "punk - new wave":("панк-рок","нью-вейв"),
    "alternatif et indé":("альтернативный рок","инди"),
    "alternatif et inde":("альтернативный рок","инди"),
    "альтернативная музыка":("альтернативный рок",),
}
UNRELIABLE=frozenset(("","auto","авто","unknown","неизвестно","other","music","people & blogs",
                      "comedy","film & animation","films/games","film/games"))
# Only combine comparable broad style families from explicitly separated
# metadata. Hyphens in genres are not delimiters; / first uses exact aliases.
ROCK_FAMILY=frozenset((
    "рок","хард-рок","метал","альтернативный рок","альтернативный метал","инди",
    "инди-рок","инди-поп","поп","гитарный поп","нойз-рок","нью-вейв","панк-рок",
    "психоделический рок","пост-рок","блэк-метал","дум-метал","сладж-метал",
    "ню-метал","рэп-рок","грув-метал","дэт-метал","трэш-метал","хеви-метал","пауэр-метал",
))
def normalize_tag(value):
    if not isinstance(value,str):return ""
    value=unicodedata.normalize("NFKC",value).casefold().replace("ё","е")
    value=value.replace("–","-").replace("—","-")
    return " ".join(value.split())

def legacy_profiles(genres,tag):
    # EXACT original classification and blending. Do not deduplicate previous
    # manual+tag weights: that would alter accepted old color movement.
    names=[n.strip() for n in genres.split(",") if n.strip() in PROFILES]
    tag=ALIASES.get(tag,tag)
    if tag in PROFILES and (not names or tag not in ("рок","метал")):
        names.append(tag)
    return tuple(names)

def _token(value):
    value=normalize_tag(value)
    if value in UNRELIABLE:return ()
    if value in EXTRA_ALIASES:return EXTRA_ALIASES[value]
    value=ALIASES.get(value,value)
    return (value,) if value in OPTIONAL_PROFILES else ()

def metadata_priors(value):
    value=normalize_tag(value)
    exact=_token(value)
    if exact:return exact
    if value in UNRELIABLE:return ()
    # Only explicit separators. Reject incomplete/unrecognized/cross-family
    # lists instead of privileging whichever familiar word happens to appear.
    parts=re.split(r"\s*(?:;|,|&|/)\s*",value)
    if len(parts)<2 or len(parts)>8:return ()
    tokens=[_token(part) for part in parts]
    if not all(tokens):return ()
    result=tuple(dict.fromkeys(n for part in tokens for n in part))
    return result if len(result)==1 or set(result)<=ROCK_FAMILY else ()

def optional_prior(genres,tag):
    manual=[n.strip() for n in genres.split(",") if n.strip() in PROFILES]
    old=legacy_profiles(genres,tag)
    # Existing artist preferences, including old blended recognized tags,
    # retain exact names and weights; no new metadata prior overrides them.
    if manual:return old,"artist"
    # New explicitly written artist profile aliases use only optional priors.
    explicit=normalize_tag(genres)
    if explicit and explicit not in UNRELIABLE:
        recognized=metadata_priors(explicit)
        if recognized:return recognized,"artist"
        # Invalid explicitly selected genre must not lead to a guessed prior.
        return (old,"legacy-tag") if old else ((),"neutral")
    if old:return old,"legacy-tag"
    new=metadata_priors(tag)
    return (new,"metadata") if new else ((),"neutral")


class Profile:
    def __init__(self,genres,tag,data):
        names=legacy_profiles(genres,tag)
        self.name=names[0] if names else "авто"
        drum,speed=map(mean,zip(*(PROFILES[n] for n in names))) if names else (1.,1.)
        self.prior_names,self.prior_source=optional_prior(genres,tag)
        self.prior_name=(names[0] if self.prior_names==names and names
                         else self.prior_names[0] if len(self.prior_names)==1
                         else "смешанный" if self.prior_names else "авто")
        self.prior_drums,self.prior_speed=(map(mean,zip(*(OPTIONAL_PROFILES[n] for n in self.prior_names)))
                                          if self.prior_names else (1.,1.))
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
                 genre_profile=self.name,genre_activity=activity,
                 genre_prior=self.prior_name,genre_prior_names=self.prior_names,
                 genre_prior_source=self.prior_source,genre_prior_drums=self.prior_drums,
                 genre_prior_palette_speed=self.prior_speed)
        f["pilot_status"]+=" · "+self.name+(" / ритм" if activity>.5 else " / мелодия")
