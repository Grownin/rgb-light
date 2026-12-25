"""Only three exact original exception recordings, sealed evidence/identity."""
from pathlib import Path
from hashlib import sha256
import json,os,stat,fcntl,tempfile
from instrument_lab import read_json_file,file_digest,MAX_DECODED,MAX_MAP_PACKED
from profile_paths import DATA_HOME, LIBRARY_ROOT
SOURCE=None  # No implicit migration from an old local profile.
DST=DATA_HOME
APPROVED={}  # No packaged personal recovery approvals.

def signed(row):
    return sha256(json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def source_stamp(p):
    if LIBRARY_ROOT is None or p.resolve()!=p or not p.is_relative_to(LIBRARY_ROOT):raise ValueError("supplemental source path")
    s=p.lstat()
    if not stat.S_ISREG(s.st_mode) or not 0<s.st_size<=2*1024**3:raise ValueError("supplemental source shape")
    return dict(bytes=s.st_size,mtime_ns=s.st_mtime_ns,ctime_ns=s.st_ctime_ns,dev=s.st_dev,inode=s.st_ino)

def map_paths(root,uid):
    return {"b":root/"pilot"/(uid+".rgbz"),"c":root/"neural/maps"/(uid+".json.z"),"light":root/"neural/stems"/uid/"light.z"}

def marker(root,uid,entry):
    p=root/"alignment-exceptions-v2"/(uid+".json")
    if p.resolve()!=p or file_digest(p,1024**2)!=entry["marker_sha"]:raise ValueError("supplemental marker hash")
    m=read_json_file(p,1024**2)
    if (m["uid"]!=uid or m["track"]!=entry["name"] or m["source"]!=entry["stamp"] or m["maps"]!=entry["maps"]):
        raise ValueError("supplemental marker identity")
    expected={"pending-alignment":"pending-C-only-no-6s","verified-silent-c-only":"verified-silent-c-only",
              "verified-recovery-variant":"verified-recovery-variant"}[entry["status"]]
    if m["status"]!=expected:raise ValueError("supplemental marker status")
    return m

def checked_row(rows,uid,e):
    row=rows.get(e["name"])
    if (type(row) is not dict or row.get("id")!=uid or row.get("path")!=e["path"] or signed(row)!=e["row_sha"]
            or source_stamp(Path(e["path"]))!=e["stamp"]):
        raise ValueError("supplemental catalog or source identity changed")
    return row

def verified_maps(root,uid,e):
    for k,p in map_paths(root,uid).items():
        if p.resolve()!=p or file_digest(p,MAX_MAP_PACKED)!=e["maps"][k]:raise ValueError("supplemental map changed")

def approved_rows(target=DST):
    if target!=DST or target.resolve()!=target:raise ValueError("wrong supplemental destination")
    if not APPROVED:return {}
    if SOURCE is None:raise ValueError("explicit import source required")
    rows=read_json_file(SOURCE/"pilot/catalog.json",MAX_DECODED)
    out={}
    for uid,e in APPROVED.items():
        marker(target,uid,e)
        out[e["name"]]=checked_row(rows,uid,e)
        verified_maps(SOURCE,uid,e)
    return out

def verify_bound_song(root,uid,name):
    root=Path(root);e=APPROVED.get(uid)
    if e is None or name!=e["name"]:raise ValueError("unapproved supplemental source")
    marker(root.parent,uid,e)
    row=checked_row(read_json_file(root/"catalog.json",MAX_DECODED),uid,e)
    verified_maps(root.parent,uid,e)
    return row

def c_only_status(root,song):
    e=APPROVED.get(song.uid)
    if e is None or e["status"] not in ("pending-alignment","verified-silent-c-only"):return None
    verify_bound_song(root,song.uid,song.name)
    return e["status"]

def copy_map(src,dst,expected):
    st=src.lstat()
    if src.resolve()!=src or file_digest(src,MAX_MAP_PACKED)!=expected:raise ValueError("supplemental source map hash")
    if dst.exists() or dst.is_symlink():
        if dst.resolve()!=dst or file_digest(dst,MAX_MAP_PACKED)!=expected:raise ValueError("supplemental destination map conflict")
        return False
    dst.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if dst.parent.resolve()!=dst.parent:raise ValueError("unsafe supplemental directory")
    fd,tmp=tempfile.mkstemp(prefix=".supplemental-map-",dir=dst.parent)
    try:
        with os.fdopen(fd,"wb") as f,src.open("rb") as s:
            fcntl.ioctl(f.fileno(),0x40049409,s.fileno());f.flush();os.fsync(f.fileno())
        os.utime(tmp,ns=(st.st_atime_ns,st.st_mtime_ns))
        if file_digest(Path(tmp),MAX_MAP_PACKED)!=expected or file_digest(src,MAX_MAP_PACKED)!=expected:raise ValueError("supplemental map changed")
        os.link(tmp,dst,follow_symlinks=False)
        dfd=os.open(dst.parent,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW)
        try:os.fsync(dfd)
        finally:os.close(dfd)
    finally:os.unlink(tmp)
    return True

def refresh_locked(rows,*,target=DST):
    extra=approved_rows(target)
    out=dict(rows);have={v["id"]:k for k,v in out.items()};copied=0
    for uid,e in APPROVED.items():
        name=e["name"];row=extra[name]
        if (name in out and out[name]!=row) or (uid in have and have[uid]!=name):
            raise ValueError("supplemental catalog conflict")
        for k,src in map_paths(SOURCE,uid).items():
            copied+=copy_map(src,map_paths(target,uid)[k],e["maps"][k])
        verified_maps(target,uid,e)
        out[name]=row;have[uid]=name
    return out,copied
