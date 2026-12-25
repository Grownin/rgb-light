"""Observational 6-stem trace. All methods are called under Telemetry's lock.
No file, timer, controller or audio APIs. Contexts identify *attempts* at a
cue, not a promise that a cue was lost: later frames may succeed.
"""
from collections import Counter,OrderedDict
import re

KINDS={"pitch-up","pitch-down","guitar-entry","guitar-repeat","stereo-left","stereo-right"}
ROLES={"voice","guitar","stereo-left","stereo-right"}
SOURCES={"primary-6s-pyin","primary-6s-guitar","primary-6s-stereo"}
STATES={"disabled","scheduler_off","no_room","no_loader","waiting","ready","loading","missing","stale","invalid","no-supported-cues","unmapped"}
GATES={"no_approved_bulk","native","calibrated_palette_priority","stop","limit","cooldown","stale_plan","old_window","not_eligible_patch","already_acked","proposal_error","weak_priority","commit_veto"}
UID=re.compile(r"[0-9a-f]{64}-[1-9][0-9]{0,9}")
def checked(c):
    if type(c) is not dict:return None
    fields=("start_ms","end_ms","evidence_ms");vs=[c.get(k) for k in fields]
    if not all(type(x) is int and 0<=x<=10800000 for x in vs) or not vs[2]<=vs[0]<vs[1]:return None
    if not all(type(c.get(k)) is str and c[k] in allowed for k,allowed in (("kind",KINDS),("role",ROLES),("source",SOURCES))):return None
    return {k:c[k] for k in (*fields,"kind","role","source")}

class PrimaryTrace:
    def __init__(self):
        self.status=None;self.frames=OrderedDict();self.cues=OrderedDict();self.summary=Counter()
        self.heartbeat=None;self.requested=self.enabled=False;self.last_clock=None;self.tokens=16.;self.muted=0
    def _row(self,kind,data,clock):
        now=float(clock());prev=self.last_clock
        self.tokens=min(16.,self.tokens+max(0.,now-prev)*2.) if prev is not None else self.tokens
        self.last_clock=now
        if self.tokens<1:self.muted+=1;return []
        self.tokens-=1
        out=(kind,data|{"notes_throttled":self.muted});self.muted=0
        return [out]
    def config(self,fields):
        self.requested=fields.get("requested") is True;self.enabled=fields.get("effective") is True
    def observe(self,ctx,f,clock):
        track=ctx.get("track");fid=ctx.get("frame_id");epoch=ctx.get("map_epoch")
        if not isinstance(track,str) or type(fid) is not int:return []
        uid=f.get("primary_reaction_uid")
        if type(uid)!=str or not UID.fullmatch(uid):uid=None
        state=f.get("_primary_trace_state","waiting") if self.enabled else ("scheduler_off" if self.requested else "disabled")
        if type(state)!=str or state not in STATES:state="waiting"
        identity=(track,uid,epoch);tag=identity+(state,);rows=[]
        now=clock()
        changed=(tag!=self.status or self.heartbeat is None or now-self.heartbeat>=30.)
        incoming=f.get("primary_reaction_candidate") if self.enabled and uid else None
        if not changed and incoming is None:return []
        info={k:ctx.get(k) for k in ("track","position_s","frame_id","map_epoch")}|{"uid":uid}
        if changed:
            self.status=tag;self.heartbeat=now;rows+=self._row("primary_state",info|{"state":state,"requested":self.requested,"effective":self.enabled},clock)
        if not self.enabled or not uid:return rows
        c=checked(incoming)
        if c is None:return rows
        key=identity+(c["start_ms"],c["evidence_ms"],c["kind"],c["role"])
        self.frames[fid]=key
        if len(self.frames)>512:self.frames.popitem(last=False)
        if key not in self.cues:
            self.cues[key]=[info,c,set()];self.summary["candidate_windows"]+=1
            if len(self.cues)>128:self.cues.popitem(last=False)
            rows+=self._row("primary_candidate",info|{"cue":c},clock)
        return rows
    def unmapped(self,ctx,clock):
        if not self.requested or self.status==("unmapped",):return []
        self.status=("unmapped",)
        return self._row("primary_state",{"track":ctx.get("track"),"state":"unmapped","requested":True,"effective":self.enabled},clock)
    def reason(self,ctx,name,clock):
        if not self.enabled:return []
        key=self.frames.get(ctx.get("frame_id"));v=self.cues.get(key)
        if v is None or ctx.get("track")!=key[0] or ctx.get("map_epoch")!=key[2]:return []
        info,c,seen=v
        if name in seen:return []
        seen.add(name);self.summary[name]+=1
        if name=="ack":return []  # Original separate primary_reaction_ack is authoritative.
        d=info|{k:ctx[k] for k in ("frame_id","position_s") if k in ctx}
        return self._row("primary_block_observed",d|{"cue":c,"reason":name},clock)
