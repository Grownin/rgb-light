import json,tempfile,time
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch,Mock
from historical_ack_0219 import *
from telemetry import Telemetry,ObservedProxy
D="1"*64;L="00000001-0000000000000001-0000000000000001";L2=L[:-1]+"2"
U="a"*64+"-12345"
CTX={"track":"C · AI · secret song name","map_uid":U,"map_epoch":1,"cues":{"mapped":True},"sync_generation":1,"sync_anchor_uid":U}
def receipt(before,after,link=L,generation=1,device=D):
    return dict(device=device,link=link,generation=generation,before=before,after=after)

class Fixture:
    def __init__(self,rec=None):self.t=1.;self.wall=1000.;self.seq=0;self.rec=rec or Recorder(D);self.rows=[]
    def send(self,route,runs,*,gap=.04,cost=.05,ctx=CTX,bri=3,confirmed=True,link=L,generation=1,device=D,override=None):
        self.t+=gap;end=self.t+cost;self.wall+=gap+cost
        r=override or receipt(self.seq,self.seq+1,link,generation,device)
        row=self.rec.observe(ctx,route,runs,bri,self.t,end,self.wall,"session",r,confirmed=confirmed)
        self.seq+=1;self.t=end
        if row:self.rows.append(row)
        return row
    def pairs(self,gap=.04,count=24,n=3):
        self.send("fill",1)
        for i in range(count):
            self.send("bulk",n,cost=.05+i*.001)
            self.send("fill",1,gap=gap,cost=.03+i*.001)
        return self.rows

class HistoryTests(TestCase):
    def test_delayed_not_rapid_and_exact_and_expiry(self):
        f=Fixture();f.pairs()
        q=qualify(f.rows,D,f.wall)
        self.assertEqual(len(q),1);r=q[0]
        self.assertEqual((r["runs"],r["return_gap_class"],r["entry_n"],r["return_n"]),(3,"delayed",24,24))
        self.assertFalse(r["authority"]);self.assertAlmostEqual(r["entry_guard_s"],.113)
        self.assertAlmostEqual(r["return_gap_max_s"],.04)
        self.assertEqual(qualify(f.rows,D,f.wall+AGE+1),[])
        # A sparse genuine rapid lane is not created from delayed data.
        f.pairs(.004,count=3,n=4)
        self.assertNotIn("rapid",{x["return_gap_class"] for x in qualify(f.rows,D,f.wall)})
    def test_rapid_brightness_same_exact_no_mixing(self):
        f=Fixture();f.pairs(.006,count=24,n=2)
        self.assertEqual(qualify(f.rows,D,f.wall)[0]["return_gap_class"],"rapid")
        for _ in range(24):
            f.send("bulk",4,bri=5);f.send("fill",1,bri=3,gap=.006)
        self.assertEqual({x["runs"] for x in qualify(f.rows,D,f.wall)},{2})
    def test_reconnect_failure_gap_old_duplicate(self):
        f=Fixture();self.assertEqual(f.send("bulk",3)["route"],"bulk")
        self.assertEqual(f.send("fill",1,link=L2)["route"],"fill")
        self.assertTrue(f.rec.blocked)
        self.assertIsNone(f.send("bulk",3,link=L2,confirmed=False))
        self.assertEqual(f.send("fill",1,link=L2)["route"],"fill")
        self.assertIsNone(f.send("fill",1,link=L2,override=receipt(2,3,L2)))
        self.assertEqual(f.send("bulk",3,link=L2)["route"],"bulk")
        self.assertIsNone(f.send("fill",1,link=L2,device="2"*64))
        self.assertEqual(f.send("fill",1,link=L2)["route"],"fill")
        self.assertEqual(f.send("bulk",3,link=L2,ctx=CTX|{"map_epoch":2})["route"],"bulk")
        self.assertEqual(f.send("fill",1,link=L2,gap=2)["route"],"fill")
        self.assertTrue(f.rec.blocked)
        self.assertEqual(f.send("bulk",3,link=L2)["route"],"entry")
        self.assertFalse(f.rec.blocked)
    def test_persistence_reopen_ttl_no_title_and_malformed(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"history";f=Fixture();f.pairs()
            path=root/(D+".json")
            rows=persist(path,D,f.rows,f.wall);self.assertEqual(rows,read(path,D,f.wall))
            text=path.read_text()
            self.assertNotIn("secret",text);self.assertNotIn(U,text)
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            self.assertEqual(read(path,D,f.wall+AGE+1),[])
            o=json.loads(text);o["device"]="2"*64;path.write_text(json.dumps(o))
            with self.assertRaises(ValueError):read(path,D,f.wall)
    def test_async_real_hook_fake_receipt_no_extra_calls(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"history";now=[1.]
            t=Telemetry(clock=lambda:now[0]);t.start()
            h=HistoricalAckTiming(D,root=root);t.historical_ack_timing=h
            class Proxy:
                def __init__(self):self.calls=[];self.seq=0
                def api(self,endpoint,**kwargs):
                    self.calls.append(endpoint);now[0]+=.05;self.seq+=1;return True
                def confirmed_transport_result(self,e,r):return r is True
                def transport_receipt(self):return receipt(self.seq-1,self.seq)
            p=Proxy();o=ObservedProxy(p,t,CTX,3)
            o.api("diy_fill",leds=200,rgb="000102")
            now[0]+=.04
            o.api("diy_upload",pixels=("#000102",)*100+("#010101",)*100)
            now[0]+=.04
            o.api("diy_fill",leds=200,rgb="000102")
            t.stop()
            self.assertEqual(p.calls,["diy_fill","diy_upload","diy_fill"])
            self.assertIsNone(t.passive_timing)
            s=t.snapshot()["historical_ack_timing"]
            self.assertEqual(s["n"],3);self.assertFalse(s["authority"]);self.assertEqual(s["estimates"],[])
            reopened=HistoricalAckTiming(D,root=root)
            try:self.assertEqual(reopened.snapshot()["n"],3)
            finally:reopened.close()
    def test_conflicting_duplicate_or_invalid_pair_rejected(self):
        f=Fixture();f.pairs(count=2)
        row=f.rows[1]|{"cost":.7}
        with self.assertRaises(ValueError):clean(f.rows+[row],D,f.wall)
        bad=f.rows[2]|{"previous":receipt(0,1)}
        with self.assertRaises(ValueError):clean([bad],D,f.wall)
