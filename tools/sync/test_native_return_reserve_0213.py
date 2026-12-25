from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from controller_probe import short_calibration_reserve
from native_music_runtime_0212 import NativeSession,preparation_status
from neural_map import PREFIX
class Test(TestCase):
    def row(self):
        marks={"native_request_start":.001,"native_ack":35.636,"hold_end":537.208,
               "enter_request_start":537.209,"enter_write_done":538.051,"fill_request_start":538.052,"fill_ack":695.754}
        return {"kind":"accent_short_audition","route":"private_accent_short_audition","observation":"as_expected",
                "cue":{"expected_rgb":"#000001"},"audition":{"outcome":"dark_fill_acknowledged","requested_rgb":"#000001",
                "actual_rgb":"#000001","hold_ms":501.57,"hold_requested_ms":500,"style":1,"brightness":3,"leds":200,
                "marks":marks,"native_ack":"SGLS","enter_ack":False,"fill_ack":"DOOD"}}
    def test_measured_short_return(self):
        row=self.row()
        with patch("controller_probe.ProbeLab",return_value=SimpleNamespace(history=[row],write_blocked=False)):
            self.assertEqual(short_calibration_reserve("fixture","#000001"),240)
            self.assertIsNone(short_calibration_reserve("fixture","#000100"))
            row["observation"]="other"
            self.assertIsNone(short_calibration_reserve("fixture","#000001"))
    def test_known_verified_cue_veto_and_ui_status(self):
        cue={"expected_rgb":"#000001","dood_send_ms":1000,"next_protected_ms":1200}
        r={"uid":"fixture","cues":[cue]};details={}
        with patch("native_music_runtime_0212.load",return_value={"fixture":r}),patch("native_music_runtime_0212.verify",return_value=r),patch("native_music_runtime_0212.short_calibration_reserve",return_value=240),patch("native_music_runtime_0212.source_stamps",return_value=()):
            opts={"native_accent_beta":True,"sync_lock_v2":True,"scheduler_v2":True}
            smooth=SimpleNamespace(value=lambda t:0)
            self.assertIsNone(NativeSession.prepare(object(),opts,3,None,smooth,"fixture",diagnostics=details))
            self.assertEqual(details["reserve_rejected"],1)
            self.assertIn("240 мс",preparation_status(details))
            self.assertIn("200 мс",preparation_status(details))
            cue["next_protected_ms"]=1240
            details={}
            self.assertIsNotNone(NativeSession.prepare(object(),opts,3,None,smooth,"fixture",diagnostics=details))
            self.assertIsNone(preparation_status(details))
