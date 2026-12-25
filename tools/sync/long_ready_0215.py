"""Explicit long-lab registry and bounded runtime validation, no models."""
import hashlib,json,math,stat,os,re
from pathlib import Path
from dataclasses import replace
import primary_analysis_cli as cli
from instrument_lab import read_json_file,file_digest
from pilot_forms import ROOT
from profile_paths import DATA_HOME, LIBRARY_ROOT
SCOPE=os.environ.get("RGB_LIGHT_LONG_SCOPE_SHA256")  # Explicit local pinned scope only.
VARIANT="htdemucs6-long-r1"
FROZEN=DATA_HOME/"long_scope_0215.json"
WEIGHTS="34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd"
ADTOF="1bc986e596ec47ba0b44916f87cd4a39f0b2bec23596df3fb5d0e87749217320"; STEMS=("vocals","guitar","bass","drums","other","piano")
def signed(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def limits(samples):
    if type(samples) is not int or not 1200*8000<samples<=5100*8000:raise ValueError("not exact long duration")
    sec=math.ceil(samples/8000)
    return {"max_samples":(samples*44100+7999)//8000+45,"raw":min(128*1024**2,sec*24000+1024**2),
            "packed":min(72*1024**2,sec*14000+1024**2),"map":min(16*1024**2,sec*2500+1024**2)}
def source_stamp(p):
    if LIBRARY_ROOT is None or p.resolve()!=p or not p.is_relative_to(LIBRARY_ROOT):raise ValueError("bad long source path")
    s=p.lstat()
    if not stat.S_ISREG(s.st_mode) or not 0<s.st_size<=2*1024**3:raise ValueError("bad source shape")
    return [s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_dev,s.st_ino]
def analysis_name(entry):
    # The catalog key may be a deterministic alias, but the immutable lab
    # sidecar retains its original track label. Never accept an arbitrary alias.
    name=entry["name"]; uid=entry["uid"]; original=entry.get("analysis_name",name)
    if not isinstance(original,str) or not original.isprintable() or not 0<len(original)<=512:
        raise ValueError("invalid long analysis name")
    if "analysis_name" in entry and (name!=original+" · "+uid or len(name)>512):
        raise ValueError("invalid long catalog alias")
    return original
def registry(root=ROOT):
    p=root/"long-ready-0215.json"
    if (not isinstance(SCOPE,str) or re.fullmatch(r"[a-f0-9]{64}",SCOPE) is None
            or not p.exists() or not FROZEN.is_file() or FROZEN.is_symlink()):return {}
    b=read_json_file(p,1024**2)
    if b.get("schema")!=1 or b.get("scope")!=SCOPE or b.get("digest")!=signed({k:v for k,v in b.items() if k!="digest"}) or not isinstance(b.get("items"),dict) or len(b["items"])>128:
        raise ValueError("long registry identity")
    frozen=read_json_file(FROZEN,1024**2)
    if frozen.get("digest")!=SCOPE or SCOPE!=signed({k:v for k,v in frozen.items() if k!="digest"}) or not isinstance(frozen.get("items"),list) or not 0<len(frozen["items"])<=128:
        raise ValueError("long frozen source scope mismatch")
    indexes=set()
    for uid,e in b["items"].items():
        i=e["index"]
        if type(i) is not int or not 0<=i<len(frozen["items"]) or i in indexes:raise ValueError("long registry index")
        analysis_name(e)
        indexes.add(i);f=frozen["items"][i]
        if e["uid"]!=uid or e["path"]!=f["path"] or e["stamp"]!=f["stamp"] or abs(e["samples"]/8000-f["source_info"]["duration"])>.1:
            raise ValueError("long registry not a frozen source")
        if e["row"].get("id")!=uid or e["row"].get("path")!=e["path"] or set(e["maps"])!={"b","c","light"}:
            raise ValueError("long registered row identity")
    return b["items"]
def identity(song,root=ROOT,items=None):
    items=registry(root) if items is None else items
    r=items.get(song.uid)
    if not r or r["name"]!=song.name or r["uid"]!=song.uid:return None
    if read_json_file(root/"catalog.json",2*1024**2).get(song.name)!=r["row"]:raise ValueError("catalog row differs from verified long registry")
    samples=int(song.uid.rsplit("-",1)[1]);caps=limits(samples)
    if r["samples"]!=samples or not 0<=r["index"]<128 or set(r["maps"])!={"b","c","light"}:raise ValueError("long registry row")
    path=Path(r["path"])
    if source_stamp(path)!=r["stamp"]:raise ValueError("long source stale")
    return replace(song,audio=path),r,caps
def asset_key(song,entry,caps,root):
    p=root.parent/"primary-analysis-v1"/VARIANT/(song.uid+".json.z")
    def sig(x,limit):
        s=x.lstat()
        if x.resolve()!=x or not stat.S_ISREG(s.st_mode) or not 0<s.st_size<=limit:raise ValueError("untrusted long file")
        return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
    actual=source_stamp(song.audio)
    if actual!=entry["stamp"]:raise ValueError("long source changed")
    stamp=(sig(p,caps["packed"]),tuple(actual),tuple(sig(v,caps["map"]) for v in song.maps.values()))
    return p,stamp
def load_body(song,entry,caps,root):
    p,stamp=asset_key(song,entry,caps,root)
    if file_digest(p,caps["packed"])!=entry["primary_sha"]:raise ValueError("long primary hash mismatch")
    if song.name!=entry["name"]:raise ValueError("long song label mismatch")
    body=cli.validate(read_json_file(p,caps["packed"],compressed=True,raw_limit=caps["raw"]),replace(song,name=analysis_name(entry)),VARIANT,max_samples=caps["max_samples"])
    if body["extractor"]!="primary-analysis-1.1" or body["alignment"]["status"]!="supported" or set(body["sources"])!=set(("mix",*STEMS)):raise ValueError("long exact 6s roles")
    if any(body["sources"][r]["provenance"].get("model")!="6s" or body["sources"][r]["provenance"].get("weights_sha256")!=WEIGHTS
           or body["sources"][r]["provenance"].get("version")!="demucs-infer 4.4.0" for r in STEMS):raise ValueError("long model pins")
    raw=body["rhythm"]["raw_activations"]
    if type(raw) is not list or len(raw)!=2 or {r["source"] for r in raw}!={"mix","drums"} or any(r["weights_sha256"]!=ADTOF or r["missing_keys"] or r["unexpected_keys"] for r in raw):raise ValueError("long ADTOF pins")
    if body["identity"]["original_audio"]!=dict(zip(("bytes","mtime_ns","ctime_ns","dev","inode"),entry["stamp"])) or body["identity"]["maps"]!=entry["maps"]:
        raise ValueError("long sidecar identity")
    if {k:file_digest(v,caps["map"]) for k,v in song.maps.items()}!=entry["maps"] or asset_key(song,entry,caps,root)[1]!=stamp:
        raise ValueError("long source/map changed")
    return body,stamp
