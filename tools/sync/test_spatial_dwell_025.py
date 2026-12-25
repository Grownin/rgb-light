"""No player, BLE, hardware, writes, or audio: exact digital contracts."""
import unittest
from spatial_dwell_025 import Lease,MEASURED_PAIR,match_intent,ordinary,shape

A,B="#010102","#010201"
C,D="#020103","#020301"
Q=(A,)*45+(B,)*66+(A,)*89
R=(C,)*45+(D,)*66+(C,)*89
F={"mapped":True,"direct_fill":True,"ai_section":"verse","ai_age":2.1,
   "kick_age":80,"next_kick":151,"ai_left":2.}
K=(21,3)

class SpatialDwell(unittest.TestCase):
    def setUp(self):
        self.lease=Lease.seed(Q,F,K,10.,10.20,.047)
        self.assertIsNotNone(self.lease)

    def plan(self,**changes):
        x=dict(f=F,token=K,generated=10.30,now=10.33,fill_code=C,
               target=R,bulk=.207,fill=.047)
        return self.lease.plan(**(x|changes))

    def test_known_pair_and_empty_or_fine_reject(self):
        self.assertEqual(frozenset(self.lease.shape.colors),MEASURED_PAIR)
        self.assertEqual(self.lease.shape.runs,3)
        self.assertIsNone(shape((A,B)*100))
        self.assertIsNone(shape(("#000000",)*100+(A,)*100))
        self.assertIsNone(shape((A,)*198+(B,)*2))
        self.assertIsNone(shape((A,)*50+("#01 00",)*150))
        self.assertIsNone(shape((A,)*50+([],)*150))

    def test_remap_existing_hue_large_zones_and_exact_multiset(self):
        k,p=self.plan()
        self.assertEqual(k,"continuation")
        self.assertEqual(p,R)
        self.assertEqual(shape(p).blue,self.lease.shape.blue)
        self.assertEqual(shape(p).runs,self.lease.shape.runs)
        for x in p:
            actual=bytes.fromhex(x[1:]);base=bytes.fromhex(C[1:])
            self.assertEqual(sorted(actual),sorted(base))
            self.assertEqual(sum(actual),sum(base))
            self.assertEqual(max(actual),max(base))
            self.assertNotEqual(x,"#000000")
        self.assertIsNone(self.plan(target=(C,)*200))
        self.assertIsNone(self.plan(target=(C,)*155+("#020400",)*45))
        self.assertIsNone(match_intent("#010 01",Q))

    def test_same_budget_holds_only_an_already_acknowledged_frame(self):
        self.assertEqual(self.plan(fill_code=A),("hold",None))
        self.assertEqual(self.plan(fill_code=B),("hold",None))
        self.assertIsNone(self.plan(fill_code="#020202"))
        self.assertGreaterEqual(self.lease.until,self.lease.opened+.23)
        self.assertAlmostEqual(self.lease.opened,10.20)
        self.assertIsNone(self.plan(fill_code=B,now=10.95,generated=10.93))

    def test_protected_markers_current_epoch_seek_and_brightness(self):
        for k in ("drum","lit","impact","whole","ai_cut","ai_fade","ai_relight",
                  "ai_blackout","ai_gap","native_gradient","ai_pair","hold","reserve_bass"):
            with self.subTest(marker=k):
                self.assertFalse(ordinary(F|{k:True}))
                self.assertIsNone(self.plan(f=F|{k:True}))
        for args in ({"token":(22,3)},{"token":(21,2)},{"f":F|{"ai_section":"chorus"}},
                     {"f":F|{"next_kick":45}},{"f":F|{"ai_left":.35}},
                     {"now":10.44},{"now":10.18,"generated":10.14}):
            self.assertIsNone(self.plan(**args))

    def test_unmeasured_slow_or_failed_is_not_a_lease(self):
        self.assertIsNone(Lease.seed(Q,F,K,10.,10.20,None))
        self.assertIsNone(Lease.seed(Q,F|{"ai_left":.4},K,10.,10.20,.047))
        for v in (None,.251,.63,1.06,float("inf")):
            self.assertIsNone(self.plan(bulk=v))
        self.assertIsNone(self.plan(fill=.081))
        self.assertIsNone(self.lease.advanced(R,self.lease.until))

    def test_two_transmissions_bound_no_renewal_without_new_original_ack(self):
        l1=self.lease.advanced(R,10.54)
        l2=l1.advanced(Q,10.74)
        self.assertEqual(l2.continuations,2)
        self.assertEqual(l2.opened,self.lease.opened)
        self.assertEqual(l2.until,self.lease.until)
        self.assertIsNone(l2.plan(F,K,10.75,10.77,C,R,.21,.046))
        self.assertIsNone(l2.advanced(tuple(reversed(R[15:]+R[:15])),10.79))
