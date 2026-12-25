"""Compact transport diagnostics; no decisions or hardware calls."""
from collections import Counter
from math import isfinite
from passive_timing_0214 import valid_receipt
from ack_classes_0218 import context
def finite(x):return type(x) in (int,float) and isfinite(x)
def small(x):return x[:80] if type(x) is str else None

class PipelineProof:
    def __init__(self):
        self.plan=None;self.eligible=None;self.sent=None;self.ack=None;self.blocked=None;self.last_hold=None
        self.previous=None;self.counts=Counter();self.reasons=Counter()
    def _mark(self,ctx,**kwargs):
        return dict(frame_id=ctx.get("frame_id"),position_s=ctx.get("position_s"),**kwargs)
    def break_chain(self):
        self.previous=None
    def event(self,kind,ctx,fields):
        if kind=="intent":
            self.plan=self._mark(ctx,stage="planned",runs=ctx.get("runs"))
            self.counts["planned"]+=1
        elif kind=="slot_evaluated" and fields.get("reason")=="selected":
            self.eligible=self._mark(ctx,stage="eligible",runs=fields.get("target_runs"))
            self.counts["eligible"]+=1
        elif kind=="optional_rank":
            self.eligible=self._mark(ctx,stage="eligible",rank=small(fields.get("winner")),reason=small(fields.get("reason")))
            self.counts["rank_conflict"]+=1
        elif kind in ("slot_rejected","scheduler_veto"):
            reason=small(fields.get("reason"))
            if reason:
                self.blocked=self._mark(ctx,stage="blocked",reason=reason)
                if reason in self.reasons or len(self.reasons)<64:self.reasons[reason]+=1
        elif kind=="sent":
            self.sent=self._mark(ctx,stage="sent",route=fields.get("route"),runs=fields.get("runs"))
            self.counts["sent"]+=1
        elif kind=="map_changed" or kind=="stale_ack" or kind=="skip" and fields.get("reason")=="unmapped":
            self.break_chain()
        elif kind=="failed":
            self.break_chain();self.counts["failed"]+=1
    def acknowledge(self,ctx,route,runs,bri,sent,ack,session,receipt,confirmed):
        verified=confirmed is True and type(receipt) is dict and valid_receipt(receipt,receipt.get("device"))
        ident=context(ctx,session,bri)
        proof=verified and ident is not None and route in ("fill","bulk") and finite(sent) and finite(ack) and 0<=sent<=ack<=sent+30
        self.ack=self._mark(ctx,stage="ack" if proof else "unverified_reply",route=route,runs=runs,
                           elapsed_ms=round(1000*(ack-sent),3) if finite(ack) and finite(sent) and ack>=sent else None,
                           optical_proven=False)
        self.counts["ack_verified" if proof else "unverified_reply"]+=1
        prev=self.previous;self.previous=None
        if not proof:return
        if prev is not None:
            identity,r,old_ack,old_route,old_runs,old_ctx=prev
            continuous=(ident==identity and all(r[k]==receipt[k] for k in ("device","link","generation"))
                        and r["after"]==receipt["before"] and old_ack<=sent)
            if continuous:
                self.last_hold=dict(frame_id=old_ctx.get("frame_id"),position_s=old_ctx.get("position_s"),
                                    route=old_route,runs=old_runs,next_route=route,
                                    idle_between_requests_ms=round(1000*(sent-old_ack),3),
                                    ack_to_ack_ms=round(1000*(ack-old_ack),3),optical_proven=False,
                                    basis="same link sequence; host ACK to next send/ACK; not visual dwell")
        self.previous=(ident,dict(receipt),ack,route,runs,{"frame_id":ctx.get("frame_id"),"position_s":ctx.get("position_s")})
    def snapshot(self,cold):
        return dict(authority=False,planned=self.plan,eligible=self.eligible,sent=self.sent,ack=self.ack,
                    blocked=self.blocked,hold=self.last_hold,counts=dict(self.counts),block_reasons=dict(self.reasons),
                    timing_state=cold,optical_proven=False)
