"""Source-only 6s diagnostics; no audio, files, networking or BLE."""
import unittest
from unittest.mock import Mock
from pathlib import Path
import ab_lab
from telemetry import Telemetry
from ab_sim import effective
from instrument_cues_v2 import CueEvent
from music_visuals import DEFAULTS
from neural_map import PREFIX

UID='b'*64+'-43050'
T=PREFIX+'Example'
CUE=CueEvent(1000,2500,880,"guitar","guitar-entry","primary-6s-guitar").public()

class Test013(unittest.TestCase):
 def test_scoped_sparse_bounded_join(self):
    t=Telemetry(clock=lambda:123.0);t.start()
    sink=Mock();t.journal=sink
    t.event("primary_session",requested=True,effective=True)
    f=dict(mapped=True,primary_reaction_uid=UID,_primary_trace_state="ready",primary_reaction_candidate=CUE)
    ids=[]
    for i in range(180):
        ctx={"track":T,"map_epoch":4,"position_s":1+i*.001}
        ids.append(t.frame(T,ctx["position_s"],f,context=ctx))
        t.event("skip",ctx,reason="dedup")
        t.event("_primary_gate",ctx,reason="old_window")
    t.event("primary_reaction_ack",ctx,instrument_cue=CUE)
    self.assertEqual(t.counts["primary_state"],1)
    self.assertEqual(t.counts["primary_candidate"],1)
    self.assertEqual(t.counts["primary_block_observed"],2)
    self.assertEqual(t.primary_trace.summary["ack"],1)
    t.event("skip",ctx|{"track":T+"2"},reason="hold")
    self.assertNotIn("skip:hold",t.primary_trace.summary)
    t.event("skip",{"track":"A"},reason="unmapped")
    t.event("skip",{"track":"A"},reason="unmapped")
    t.frame(T,2,f,context={"map_epoch":5})
    self.assertEqual(t.counts["primary_state"],3);self.assertEqual(t.counts["primary_candidate"],2)
    rows=[c.args[0] for c in sink.put.call_args_list if c.args[0]["event"].startswith("primary")]
    self.assertFalse(any("rle" in r or "cues" in r for r in rows if r['event']!="primary_reaction_ack"))
    self.assertFalse(any(r["event"]=="_primary_gate" for r in rows))
 def test_disabled_unknown_and_churn(self):
    t=Telemetry(clock=lambda:1.);t.start()
    t.event("primary_session",requested=True,effective=False)
    for i in range(3000):t.frame(T+str(i),2,{"primary_reaction_candidate":CUE},context={"map_epoch":i})
    self.assertLessEqual(t.counts["primary_state"],16);self.assertFalse(t.counts["primary_candidate"])
    self.assertEqual(t.primary_trace.summary,{})
    self.assertEqual(t.primary_trace.status[-1],"scheduler_off")
 def test_request_public_primary_switch_only(self):
    req=dict(op="start",track=T,a="primary-off",b="primary-on",radio="nominal",comparison="fixed")
    state=dict(settings=DEFAULTS,choices={"pilot":[T]},brightness=3)
    q=ab_lab.request(req,state)
    a=effective(q["settings"],q["a"]);b=effective(q["settings"],q["b"])
    self.assertEqual({k for k in a if a[k]!=b[k]},{"primary_reaction"})
