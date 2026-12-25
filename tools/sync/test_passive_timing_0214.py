import unittest, tempfile, pathlib, json, time, os
from unittest.mock import patch
from passive_timing_0214 import *
from engine import Proxy
from telemetry import Telemetry,ObservedProxy
from send_policy import Policy
from music_visuals import DEFAULTS,settings
from native_music_plan_0212 import normalize_settings
D="a"*64;L="00000001-0000000000000001-0000000000000001"
CTX={"track":"C · AI · fixture","map_epoch":1,"cues":{"mapped":True}}
def stamp(a,b,**kw):return dict(device=D,link=L,generation=0,before=a,after=b)|kw
def pair(rec,**kwargs):
    rec.observe(CTX,"bulk",5,3,1.,1.2,1000.,"s",stamp(0,4))
    args=dict(ctx=CTX,route="fill",runs=1,brightness=3,sent=1.201,ack=1.29,wall=1000.09,session="s",receipt=stamp(4,5))
    return rec.observe(**(args|kwargs))
def rows(now=1000.):
    out=[]
    for i in range(24):
        n=3 if i%2 else 5
        for j,k in enumerate(("compact","rapid")):
            out.append(dict(id=("%064x"%(i*2+j+1)),at=now-i,route=k,runs=n,cost=.21 if j==0 else .09,gap=.001 if j else None))
    return out
class Test(unittest.TestCase):
    def test_exact_pair_and_delayed_not_counted(self):
        r=Recorder(D);x=pair(r)
        self.assertEqual(x["route"],"rapid");self.assertEqual(x["runs"],5)
        self.assertEqual(pair(Recorder(D),sent=1.215)["route"],"delayed")
        self.assertEqual(pair(Recorder(D),sent=2.7,ack=2.8)["route"],"idle")
    def test_reconnect_intervening_write_epoch_and_unknown(self):
        for overrides in ({"receipt":stamp(5,6)},{"receipt":stamp(4,5,generation=1)},{"receipt":stamp(4,5,link=L[:-1]+"2")},
          {"ctx":CTX|{"map_epoch":2}},{"ctx":CTX|{"sync_generation":4}},{"ctx":CTX|{"track":"C · AI · other"}},{"brightness":2},{"session":"other"}):
            self.assertEqual(pair(Recorder(D),**overrides)["route"],"idle")
        self.assertIsNone(pair(Recorder(D),receipt=None));self.assertIsNone(pair(Recorder(D),confirmed=False))
        self.assertIsNone(pair(Recorder(D),ctx=CTX|{"cues":{"mapped":False}}))
        self.assertIsNone(pair(Recorder(D),brightness=8))
    def test_qualifies_only_real_counts_and_conservative_tails(self):
        r=rows();p=qualify(r,12000.,1000.)
        self.assertEqual(p.allowed_runs,(3,5));self.assertEqual(p.basis,"passive-physical-ack")
        self.assertLess(p.stamp,12000.);self.assertGreaterEqual(p.bulk_tail,.30);self.assertGreaterEqual(p.restore_tail,.14)
        self.assertIsNone(qualify(r[:-2],12000.,1000.))
        self.assertIsNone(qualify(r,12000.,50000.))
        r.append(dict(id="f"*64,at=999.,route="compact",runs=7,cost=.4,gap=None))
        self.assertIsNone(qualify(r,12000.,1000.))
    def test_atomic_store_separate_identity_no_raw_music_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)/"passive";p=root/(D+".json")
            a=rows();persist(p,D,a[:20],1000.);persist(p,D,a[20:],1000.)
            self.assertEqual(len(read(p,D,1000.)),48)
            persist(p,D,a,1000.);self.assertEqual(len(read(p,D,1000.)),48)
            self.assertEqual(read(p,D,50000.),[])
            self.assertNotIn("track",p.read_text());self.assertEqual(p.stat().st_mode&0o777,0o600)
            with self.assertRaises(ValueError):read(p,"b"*64,1000.)
    def test_worker_writes_only_actual_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp)/"passive";t=PassiveTiming(D,root=root,wall=lambda:1000.09)
            t.observe(CTX,"bulk",5,3,1.,1.2,1000.,"s",stamp(0,4))
            t.observe(CTX,"fill",1,3,1.201,1.29,1000.09,"s",stamp(4,5))
            t.close();t.worker.join(2)
            self.assertFalse(t.error);self.assertEqual({r["route"] for r in read(t.path,D,1000.09)},{"compact","rapid"})
    def test_policy_only_qualified_counts_and_default_off(self):
        p=Policy();p.lane(1).prior=(990.,.30);p.lane("fill").prior=(990.,.04);p.compact_bootstrap_restore=(990.,.14);p.compact_bootstrap_runs=frozenset((3,5))
        f={"mapped":True,"kick_age":100,"next_kick":150,"ai_left":2.}
        self.assertEqual(p.deadline(f,1000.,1000.,5),"allow")
        self.assertEqual(p.deadline(f,1000.,1000.,7),"bootstrap_unmeasured_count")
        self.assertEqual(p.deadline(f|{"lit":True},1000.,1000.,5),"protected")
        self.assertEqual(p.deadline(f|{"ai_section":"intro"},1000.,1000.,5),"bootstrap_quiet_section")
        self.assertFalse(DEFAULTS["persistent_ack_timing"])
        self.assertEqual(normalize_settings({"persistent_ack_timing":False,"mode":"x"}),{"mode":"x"})
        self.assertIn("persistent_ack_timing",normalize_settings({"persistent_ack_timing":True}))
    def test_actual_proxy_json_receipt_only_current_reply(self):
        p=Proxy()
        with patch.object(p,"request",return_value=(200,"application/json",json.dumps({"ok":"fixture","transport_identity":D}).encode())):
            self.assertEqual(p.api("status"),"fixture")
        with patch.object(p,"request",return_value=(200,"application/json",json.dumps({"ok":None,"transport_receipt":stamp(0,4)}).encode())):
            self.assertIsNone(p.api("diy_upload",pixels=[]))
            self.assertEqual(p.transport_receipt(),stamp(0,4))
        with patch.object(p,"request",return_value=(200,"application/json",b'{"ok":"DOOD"}')):
            p.api("diy_fill");self.assertIsNone(p.transport_receipt())
        with patch.object(p,"request",return_value=(500,"application/json",b'{"error":"bad"}')):
            with self.assertRaises(RuntimeError):p.api("diy_fill")
            self.assertIsNone(p.transport_receipt())
