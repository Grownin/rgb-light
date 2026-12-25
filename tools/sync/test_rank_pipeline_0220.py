from unittest import TestCase
from unittest.mock import Mock
from arrangement_013 import ArrangementPatch,Cue
from envelope_wave_012 import BassPatch,BassPulse
from optional_rank_0220 import compare,geometry
from pipeline_proof_0220 import PipelineProof
import engine
from music_visuals import DEFAULTS
A="#010102";B="#010201";BASE=(A,)*95+(B,)*105
ROOM=(47,111,200)
F=dict(mapped=True,kick_age=100,next_kick=200)
P=BassPulse(8.,9.,11.5,3,10.3)
def wave():return BassPatch((A,)*102+(B,)*98,1,7,95,(A,B),"observed-cool-pair")
def arr(kind="texture",changes=("bass:down","guitar:up"),remains=(),at=9.6,end=11.7,known=True):
    return ArrangementPatch((A,)*87+(B,)*113,-8,95,(A,B),known,Cue(kind,9.5,end,at,changes,remains),0)
CTX={"track":"C · AI · control","map_uid":"a"*64+"-12345","map_epoch":1,"cues":{"mapped":True},"frame_id":1,"position_s":10.}
D="b"*64;L="00000001-0000000000000001-0000000000000001"
def receipt(a,b,link=L):return dict(device=D,link=link,generation=1,before=a,after=b)

class Rank(TestCase):
    def test_only_stronger_evidence_can_override(self):
        self.assertEqual(compare(BASE,F,P,wave(),arr(),position=10.,age=.04),("arrangement","verified_sustained_relative_exchange"))
        self.assertEqual(compare(BASE,F,P,wave(),arr("layer-gap",("guitar","drums"),("vocals",)),position=10.,age=.04)[0],"arrangement")
        for candidate in (arr(known=False),arr(at=10.1),arr(end=10.1),arr(changes=("bass:up","guitar:up")),arr("bass-bed",("bass",))):
            self.assertEqual(compare(BASE,F,P,wave(),candidate,position=10.,age=.04)[0],"wave")
        self.assertEqual(compare(BASE,F|{"impact":True},P,wave(),arr(),position=10.,age=.04)[0],"wave")
        self.assertIsNone(geometry(BASE,("#000000",)*200))
    def test_default_off_no_generic_renderer_key(self):
        s=engine.Sync(Mock())
        self.assertFalse(s.state()["settings"]["optional_conflict_rank"])
        self.assertNotIn("optional_conflict_rank",DEFAULTS)
        from native_music_plan_0212 import normalize_settings
        self.assertEqual(normalize_settings(s.state()["settings"]),normalize_settings(s.state()["settings"]|{"optional_conflict_rank":True}))
        self.assertEqual(compare(BASE,F|{"native_gradient":True},P,wave(),arr(),position=10.,age=.04)[0],"wave")
        s.command("settings",3,options={"optional_conflict_rank":True})
        s.update(mode="music")
        with self.assertRaises(ValueError):s.command("settings",3,options={"optional_conflict_rank":False})
        s.proxy.api.assert_not_called()

class Diagnostics(TestCase):
    def test_exact_receipt_route_and_host_hold_not_optical(self):
        p=PipelineProof();p.event("intent",CTX|{"runs":3},{})
        p.event("slot_evaluated",CTX,{"reason":"selected","target_runs":3})
        p.event("sent",CTX,{"route":"bulk","runs":3})
        p.acknowledge(CTX,"bulk",3,3,1.,1.2,"s",receipt(0,4),True)
        p.acknowledge(CTX|{"frame_id":2},"fill",1,3,2.,2.04,"s",receipt(4,5),True)
        s=p.snapshot("cold")
        self.assertEqual(s["counts"]["ack_verified"],2)
        self.assertEqual(s["hold"]["idle_between_requests_ms"],800)
        self.assertEqual(s["hold"]["ack_to_ack_ms"],840)
        self.assertFalse(s["hold"]["optical_proven"])
        p.event("slot_rejected",CTX,{"reason":"missing_recovery_measurement"})
        p.acknowledge(CTX,"bulk",3,3,3.,3.2,"s",None,True)
        s=p.snapshot("cold")
        self.assertEqual(s["ack"]["stage"],"unverified_reply")
        self.assertEqual(s["blocked"]["reason"],"missing_recovery_measurement")
        self.assertEqual(s["hold"]["frame_id"],1)
