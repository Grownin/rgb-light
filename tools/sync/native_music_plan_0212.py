"""Fail-closed loader for compiled, optional native music plans. No radio I/O."""
from pathlib import Path
import json
from audition_cues_0210 import _read,_int,_sha,UID,ID,DARK,SIZES,ROOT,digest,current_source
from neural_map import PREFIX
from profile_paths import DATA_HOME
PATH=DATA_HOME/"native-music-0212.json"
SCHEMA="native-music-0212-v1"
LIMIT=512*1024
IGNORE=frozenset(("pilot","sync_lock_v2","native_accent_beta","history_ack_recording","optional_conflict_rank","same_wire_creative","strict_c_priority"))
def normalize_settings(cfg):
    if type(cfg) is not dict:raise ValueError("invalid settings")
    return {k:v for k,v in cfg.items() if k not in IGNORE and not (k=="persistent_ack_timing" and v is False)}
def require(v):
    if not v:raise ValueError("invalid native music plan")
def check_rle(rows, require_pair=False):
    require(type(rows) is list and 1<=len(rows)<=200)
    colors={}
    for item in rows:
        require(type(item) is list and len(item)==2)
        n,c=item
        require(_int(n,4 if require_pair else 1,200) and type(c) is str and len(c)==7 and c.startswith("#"))
        b=bytes.fromhex(c[1:])
        require(len(b)==3 and c=="#"+b.hex())
        require(6<=sum(b)<=7 and 3<=max(b)<=5)
        colors[c]=colors.get(c,0)+n
    require(sum(colors.values())==200)
    require(all(rows[i][1]!=rows[i-1][1] for i in range(1,len(rows))))
    if require_pair:
        require(2<=len(rows)<=14 and len(colors)==2 and min(colors.values())>=24)
        a,b=sorted(tuple(bytes.fromhex(c[1:])) for c in colors)
        require(a==(b[0],b[2],b[1]))
    return [[n,list(bytes.fromhex(c[1:]))] for n,c in rows]

def load(path=PATH):
    d=json.loads(_read(path,LIMIT));require(type(d) is dict and set(d)=={"schema","tracks"} and d["schema"]==SCHEMA)
    require(type(d["tracks"]) is list and len(d["tracks"])<=64)
    out={};ids=set()
    for r in d["tracks"]:
        require(type(r) is dict and set(r)=={"track","uid","duration_ms","source","raw","settings","smoothness","brightness","room","cues","rejected"})
        name,uid,src=r["track"],r["uid"],r["source"]
        require(type(name) is str and name.isprintable() and 1<=len(name)<=512 and name not in out)
        require(type(uid) is str and UID.fullmatch(uid) and _int(r["duration_ms"],1,1200000) and _sha(r["raw"]))
        require(type(src) is dict and set(src)=={"entry","maps"} and _sha(src["entry"]))
        require(type(src["maps"]) is dict and set(src["maps"])==set(SIZES) and all(_sha(src["maps"][k]) for k in ("b","c","stem","primary_6s")))
        require(all(v is None or _sha(v) for v in src["maps"].values()))
        require(type(r["settings"]) is dict and normalize_settings(r["settings"])==r["settings"] and _int(r["smoothness"],0,100))
        require(r["brightness"]==3 and r["room"]==[47,111,200])
        require(type(r["cues"]) is list and len(r["cues"])<=32 and type(r["rejected"]) is list and len(r["rejected"])<=64)
        last=-2000
        for c in r["cues"]:
            require(type(c) is dict and set(c)=={"entry_position_ms","entry_send_ms","entry_send_offset_ms","accent_position_ms","accent_phase_ms","dood_send_ms","den_send_ms","projected_ms","expected_rgb","dark","prior_rle","prior_segments","suppressed","next_protected_ms","reason","section","selected_send_max_ms","protected_count","activated_draws","total_draws","cue_id"})
            for k in ("entry_position_ms","entry_send_ms","accent_position_ms","accent_phase_ms","dood_send_ms","den_send_ms","next_protected_ms"):
                require(_int(c[k],0,r["duration_ms"]+1000))
            require(c["entry_send_offset_ms"]==c["entry_send_ms"]-c["entry_position_ms"] and _int(c["entry_send_offset_ms"],-100,300))
            require(c["dood_send_ms"]-c["den_send_ms"]==75 and c["projected_ms"]==c["den_send_ms"]-c["entry_send_ms"]-50 and _int(c["projected_ms"],550,1800))
            require(c["next_protected_ms"]>=c["dood_send_ms"]+120 and c["dood_send_ms"]-last>=2000)
            last=c["dood_send_ms"]
            require(c["expected_rgb"] in DARK and c["dark"]==DARK[c["expected_rgb"]] and type(c["dark"]) is int)
            require(check_rle(c["prior_rle"],True)==c["prior_segments"])
            require(type(c["suppressed"]) is list and 1<=len(c["suppressed"])<=18)
            previous=-1
            for x in c["suppressed"]:
                require(type(x) is dict and set(x)=={"position_ms","send_ms","route","rle"} and x["route"] in ("fill","bulk"))
                require(_int(x["position_ms"],0,r["duration_ms"]) and _int(x["send_ms"],c["entry_send_ms"],c["dood_send_ms"]-1) and x["send_ms"]>previous)
                check_rle(x["rle"]);previous=x["send_ms"]
            require(c["suppressed"][0]["send_ms"]==c["entry_send_ms"])
            require(c["reason"] in ("downbeat","cut","part") and type(c["section"]) is str and len(c["section"])<=48)
            require(_int(c["selected_send_max_ms"],0,40) and _int(c["protected_count"],1,120000) and c["total_draws"]==36 and _int(c["activated_draws"],1,36))
            cid=c["cue_id"];require(type(cid) is str and ID.fullmatch(cid) and cid not in ids)
            require(cid==digest([uid,src,r["settings"],{k:v for k,v in c.items() if k!="cue_id"}])[:32])
            ids.add(cid)
        out[name]=r
    return out
def public(path=PATH):
    try:return {"available":True,"evaluated":[dict(track=n,count=len(r["cues"])) for n,r in load(path).items()],
                "warning":""}
    except (OSError,ValueError,TypeError,KeyError):return {"available":False,"evaluated":[],"warning":"Нет проверенных музыкальных планов."}
def verify(track,settings,brightness,room,smoothness,root=ROOT,path=PATH):
    if type(track) is not str:raise ValueError("invalid track")
    r=load(path).get(track.removeprefix(PREFIX))
    if not r or not r["cues"]:raise ValueError("Нет подходящих рассчитанных акцентов.")
    if type(room) is dict:
        if room.get("approximate") is not False:raise ValueError("room not calibrated")
        room=list(room.get("boundaries",[]))+[room.get("led_count")]
    if normalize_settings(settings)!=r["settings"] or brightness!=3 or room!=r["room"] or smoothness!=r["smoothness"]:
        raise ValueError("Настройки отличаются от проверенного плана.")
    if current_source(r,root)!=r["source"]:raise ValueError("Карта изменилась.")
    return r
