import unittest
from c_source_reservation_0222 import *
from c_cadence_0220 import Barrier

UID="b"*64+"-800000";DEV="a"*64
def model(**kw):
    values=dict(uid=UID,sensitivity=50,mode="Авто",soft=True,direct=True,offset_ms=0,neural=True,
        ai_phrases=True,phrases=False,intro_cs=0,smooth_until=0.,treble=False,treble_start_cs=0,treble_end_cs=0,
        sparse_spans=(),leads=(),duration_cs=10000)
    return AdvanceModel(**(values|kw))
def plan(intervals=()):
    return SourceReservation(model(),Barrier(UID,50,10000,tuple(intervals),tuple(x[1] for x in intervals),tuple(x[0] for x in intervals)))
def receipt(before,after):return dict(device=DEV,link="01234567-0000000000000001-0000000000000002",generation=0,before=before,after=after)
class SourceTests(unittest.TestCase):
    def test_original_exact_formula_plain_and_sparse(self):
        m=model()
        self.assertEqual(advance(m,10.,.04,0.),8)
        self.assertEqual(advance_range(m,1000,Interval(.04,.04),Interval(0.,0.)),(8,8))
        self.assertEqual(advance(m,10.,0.,0.),8)
        m=model(sparse_spans=((900,1200),),leads=((0.,20.,3),))
        for T in (.04,.041,.048,.2,.48):
            for S in (0.,.21,.7):
                actual=advance(m,10.,T,S)
                bounds=advance_range(m,1000,Interval(T,T),Interval(S,S))
                self.assertEqual(bounds,(actual,actual))
        self.assertIsNone(advance_range(model(phrases=True,smooth_until=20.),1000,Interval(.04,.05),Interval(0.,0.)))
    def test_interval_and_no_authority(self):
        p=plan();args=dict(uid=UID,sensitivity=50,raw_position_s=10.,hold_s=.45,return_s=.1,queue_age_s=.04,transport=.04,sparse=0.)
        good=source_horizon(p,**args,observed_fill=Interval(.04,.041))
        self.assertFalse(good["veto"]);self.assertFalse(good["skip_fill_authority"]);self.assertFalse(good["exact_future_cadence"])
        risk=source_horizon(p,**args,observed_fill=Interval(.029,.087))
        self.assertTrue(risk["veto"]);self.assertEqual(risk["reason"],"lead-uncertainty")
        protected=source_horizon(plan(((1040,1050),)),**args,observed_fill=Interval(.04,.041))
        self.assertTrue(protected["veto"]);self.assertEqual(protected["reason"],"known-protected-C-source")
        self.assertTrue(source_horizon(p,**(args|{"sensitivity":51}),observed_fill=Interval(.04,.041))["veto"])
        self.assertTrue(source_horizon(p,**args,observed_fill=None)["veto"])
        self.assertEqual(source_horizon(p,**args,observed_fill=Interval(.05,.086),ordinary_slot_s=.10)["reason"],"ordinary-release-tail-beyond-slot")
    def test_actual_receipts_no_fabricated_ack(self):
        x=ActualOrdinaryEnvelope(DEV,UID,1,3,"session","c"*64)
        def put(before,after,sent,ack,**kw):
            base=dict(device=DEV,uid=UID,epoch=1,brightness=3,session="session",settings_sha="c"*64,receipt=receipt(before,after),
                      sent=sent,ack=ack,ordinary=True,route="fill",confirmed=True,current=True)
            return x.observe(**(base|kw))
        self.assertFalse(put(0,1,1.,1.04,confirmed=False));self.assertIsNone(x.empirical(1.04))
        self.assertTrue(put(1,2,2.,2.04)) # initial fill, not direct
        self.assertTrue(put(2,3,3.,3.05))
        self.assertTrue(put(3,4,4.,4.04))
        self.assertTrue(put(4,5,5.,5.06))
        result=x.empirical(5.1);self.assertAlmostEqual(result.lo,.04);self.assertAlmostEqual(result.hi,.06)
        self.assertFalse(put(5,6,6.,6.2,ordinary=False,route="bulk",runs=4))
        self.assertTrue(put(6,7,6.21,6.295))
        self.assertIsNone(x.empirical(6.3,category="return-rapid",runs=4,gap_s=.01))
        # Two further actual rapid return pairs establish an exact count.
        self.assertFalse(put(7,8,7.,7.2,ordinary=False,route="bulk",runs=4))
        self.assertTrue(put(8,9,7.201,7.28))
        self.assertFalse(put(9,10,8.,8.2,ordinary=False,route="bulk",runs=4))
        self.assertTrue(put(10,11,8.205,8.29))
        ret=x.empirical(8.3,category="return-rapid",runs=4,gap_s=.005)
        self.assertIsNotNone(ret);self.assertGreater(ret.lo,.07)
        self.assertIsNone(x.empirical(8.3,category="return-delayed",runs=4,gap_s=.3))
        self.assertIsNone(x.empirical(8.3,category="return-rapid",runs=5,gap_s=.005))
        self.assertFalse(put(10,11,8.205,8.29));self.assertIsNone(x.empirical(8.3))
        self.assertFalse(put(11,12,9.,9.04,current=False));self.assertIsNone(x.empirical(9.1))
if __name__=="__main__":unittest.main()
