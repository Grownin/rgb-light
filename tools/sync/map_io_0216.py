"""Bounded, read-only JSON maps with exact UID and source file identity checks."""
import json,math,os,re,stat,zlib
from pathlib import Path
UID=re.compile(r"[a-f0-9]{64}-[0-9]{1,12}\Z")
MIB=1024**2
_JSON_TOKENS=re.compile(rb'"(?:[^"\\]|\\.)*"|[{}\[\]]')
MAX_NESTING=64

def samples(uid):
    if type(uid) is not str or not UID.fullmatch(uid):raise ValueError("map UID")
    n=int(uid.rsplit("-",1)[1])
    if not 0<n<=3*3600*8000:raise ValueError("map duration cap")
    return n

def caps(uid,kind):
    sec=(samples(uid)+7999)//8000
    packed_per,raw_per={"b":(3000,14000),"c":(1500,4000),"light":(1500,6000)}[kind]
    return min(16*MIB,MIB+sec*packed_per),min(160*MIB,2*MIB+sec*raw_per)

def sig(st):
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns

def file_stamp(path,limit):
    st=Path(path).lstat()
    if not stat.S_ISREG(st.st_mode) or not 0<st.st_size<=limit:raise ValueError("map input shape")
    return sig(st)

def read_json(path,limit,*,compressed=False,raw_limit=2*MIB):
    path=Path(path)
    if path.resolve(strict=True)!=path.absolute():raise ValueError("noncanonical map input")
    before=file_stamp(path,limit)
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        if sig(os.fstat(f.fileno()))!=before:raise ValueError("map changed while opened")
        payload=f.read(limit+1)
        if len(payload)!=before[2] or sig(os.fstat(f.fileno()))!=before:raise ValueError("map changed while read")
    if file_stamp(path,limit)!=before:raise ValueError("map replaced")
    if compressed:
        d=zlib.decompressobj()
        payload=d.decompress(payload,raw_limit+1)
        if len(payload)>raw_limit or not d.eof or d.unused_data:raise ValueError("map compression bound")
    depth=0
    for token in _JSON_TOKENS.finditer(payload):
        v=token.group()
        if v in (b"{",b"["):
            depth+=1
            if depth>MAX_NESTING:raise ValueError("map nesting bound")
        elif v in (b"}",b"]"):
            depth-=1
    def constant(x):raise ValueError("non-finite map constant")
    def floating(x):
        v=float(x)
        if not math.isfinite(v):raise ValueError("non-finite map number")
        return v
    def pairs(entries):
        d={}
        for k,v in entries:
            if k in d:raise ValueError("duplicate map key")
            d[k]=v
        return d
    try:return json.loads(payload,parse_constant=constant,parse_float=floating,object_pairs_hook=pairs)
    except RecursionError as exc:raise ValueError("map nesting bound") from exc

def load(path,uid,kind):
    packed,raw=caps(uid,kind)
    return read_json(path,packed,compressed=True,raw_limit=raw)

def validate_b(data,uid,version):
    n=samples(uid);ticks=n//80;frames=(ticks+1)//2
    if (type(data) is not dict or data.get("id")!=uid or data.get("analyzer_version")!=version
            or type(data.get("rate")) is not int or data["rate"]!=8000
            or type(data.get("duration_samples")) is not int or data["duration_samples"]!=n):
        raise ValueError("B map clock/identity")
    def ints(seq,length=None):
        return type(seq) is list and (length is None or len(seq)==length) and all(type(x) is int and 0<=x<=255 for x in seq)
    def matrix(key,count,width,optional=False):
        rows=data.get(key)
        if optional and rows in (None,[]):return
        if type(rows) is not list or len(rows)!=count or not all(ints(row,width) for row in rows):raise ValueError("B "+key+" shape")
    if not ints(data.get("fingerprint"),ticks):raise ValueError("B fingerprint")
    half=data.get("half")
    if type(half) is not list or len(half)!=3 or not all(ints(v,max(0,(n-o)//80)) for v,o in zip(half,(20,40,60))):raise ValueError("B phase shape")
    matrix("frames",frames,16);matrix("details",frames,5,True);matrix("chroma",(frames+9)//10,14)
    def events(seq,width,*,label=False,tempo=False):
        if type(seq) is not list or len(seq)>ticks+2:return False
        if any(type(x) is not list or len(x)!=width or type(x[0]) is not int or not 0<=x[0]<=ticks+2 for x in seq):return False
        if any(a[0]>b[0] for a,b in zip(seq,seq[1:])):return False
        if label:return all(type(x[1]) is str and len(x[1])<=48 and type(x[2]) is int for x in seq)
        if tempo:return all(type(x[1]) in (int,float) and math.isfinite(x[1]) and type(x[2]) is int for x in seq)
        return all(all(type(y) is int and 0<=y<=255 for y in x[1:]) for x in seq)
    for k,width in (("kicks",3),("refined",3),("beats",2),("tempo",3),("sections",3)):
        if not events(data.get(k),width,label=k=="sections",tempo=k=="tempo"):raise ValueError("B "+k+" events")
    onsets=data.get("onsets")
    if type(onsets) is not list or len(onsets)!=4 or not all(events(x,2) for x in onsets):raise ValueError("B onsets")
    return data
