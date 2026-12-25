"""Pure actor tests; no actual controller, clock, or media."""
from unittest import TestCase
from unittest.mock import patch
from native_music_runtime_0212 import NativeSession
import music_visuals
CUE={"cue_id":"c","entry_position_ms":29400,"entry_send_ms":29410,
     "accent_position_ms":30120,"accent_phase_ms":30200,"dood_send_ms":30121,"den_send_ms":30046,
     "projected_ms":586,"expected_rgb":"#000001","dark":0,"section":"verse",
     "prior_rle":[[100,"#010203"],[100,"#010302"]],"prior_segments":[[100,[1,2,3]],[100,[1,3,2]]]}
CTX={"frame_id":1,"map_epoch":3,"sync_generation":4,"track":"C · AI · fixture","sync_anchor_uid":"uid","position_s":29.4}
class Fake:
    def __init__(self,fail=False,missing=False):self.t=100.;self.calls=[];self.fail=fail;self.missing=missing
    def clock(self):return self.t
    def is_set(self):return False
    def wait(self,s):self.t+=s;return False
    def read(self):
        pos=29.410+self.t-100
        if self.fail and pos>29.55:return None
        frames=[]
        if pos>=30.111 and not self.missing:
            f={"mapped":True,"direct_fill":True,"ai_strong":True,"drum":True,"ai_section":"verse","advance":80}
            ctx=CTX|{"frame_id":11,"position_s":30.120}
            frames=[(self.t,(),f,ctx)]
        return pos,frames
    def _request(self,endpoint,timeout,body):
        self.calls.append((endpoint,body))
        if endpoint=="music_accent_begin":return {"id":body["id"],"native_ack":True,"remaining_ms":body["target_ms"]}
        if endpoint=="music_accent_den":return "den_written"
        if endpoint=="music_accent_fire":return {"id":body["id"],"outcome":"dark_ack","rgb":"#000001","marks":[{"step":"fill_request_start","ms":710.},{"step":"fill_ack","ms":797.}]}
        if endpoint=="music_accent_abort_wait":return {"outcome":"cancelled_static","rgb":"#010201"}
        raise AssertionError(endpoint)
class Test(TestCase):
    def test_default_off(self):
        self.assertFalse(music_visuals.DEFAULTS["native_accent_beta"])
        with patch("native_music_runtime_0212.load") as load:
            self.assertIsNone(NativeSession.prepare(object(),{},3,None,None,"fixture"))
            load.assert_not_called()
        with self.assertRaises(ValueError):music_visuals.settings({"native_accent_beta":1})
    def test_exact_prior_and_entry(self):
        f=Fake();r={"uid":"uid","cues":[CUE]}
        s=NativeSession(f,{"C · AI · fixture":(r,("source",))},{},f.clock)
        feat={"mapped":True,"direct_fill":True,"kick_age":50,"next_kick":100,"ai_age":1.,"ai_left":2.,"ai_section":"verse"}
        ack={"route":"bulk","map_epoch":3,"track":CTX["track"],"ack_s":99.9,"rle":CUE["prior_rle"]}
        with patch("native_music_runtime_0212.source_stamps",return_value=("source",)):
            self.assertEqual(s.pick(CTX,feat,ack,29.410),CUE)
            self.assertIsNone(s.pick(CTX,feat,ack|{"rle":[[200,"#010203"]]},29.410))
            self.assertIsNone(s.pick(CTX,feat,ack,29.500))
    def test_one_real_target_two_explicit_commits(self):
        f=Fake();s=NativeSession(f,{}, {},f.clock)
        r=s.execute(CUE,CTX,f.read,lambda raw,v:("#000001",[ "#000001" ]*12),f)
        self.assertEqual(r["outcome"],"success")
        self.assertEqual([x[0] for x in f.calls],["music_accent_begin","music_accent_den","music_accent_fire"])
        self.assertIn(CUE["cue_id"],s.used)
        self.assertEqual(r["target"][3]["frame_id"],11)
    def test_anchor_change_or_missing_actual_target_never_fires(self):
        for f in (Fake(fail=True),Fake(missing=True)):
            s=NativeSession(f,{}, {},f.clock)
            r=s.execute(CUE,CTX,f.read,lambda raw,v:("#000001",["#000001"]*12),f)
            self.assertEqual(r["outcome"],"cancelled")
            paths=[x[0] for x in f.calls]
            self.assertNotIn("music_accent_fire",paths)
            self.assertEqual(paths.count("music_accent_abort_wait"),1)
    def test_no_valid_initial_state_no_controller_call(self):
        f=Fake();s=NativeSession(f,{}, {},f.clock)
        self.assertEqual(s.execute(CUE,CTX,lambda:None,lambda a,b:None,f)["outcome"],"not_started")
        self.assertEqual(f.calls,[])
