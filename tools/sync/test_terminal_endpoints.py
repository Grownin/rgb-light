"""Exercise real local HTTP dispatch with an in-memory socket; no hardware."""
import http.client
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch
import engine
from sync import Handler,HOST,ORIGIN,context_for_state
from test_room_profile import MemorySocket
from preset_store import PresetStore,DEFAULT_CONFIG

AUTO="Авто · music CLI"
TRACK="C · AI · Test track"
OTHER="C · AI · Other track"

class TerminalEndpoints(TestCase):
    def setUp(self):
        self.radio=Mock()
        self.radio.api.side_effect=AssertionError("Unexpected radio command")
        with patch.object(engine,"neural_choices",return_value=([AUTO,TRACK,OTHER],{})):
            self.s=engine.Sync(self.radio)
        self.store=PresetStore(None)
        self.timeline=Mock()
        self.timeline.read.return_value={"schema":1,"status":"ready"}
        self.server=SimpleNamespace(sync=self.s,preset_store=self.store,timeline_view=self.timeline)

    def request(self,path,data=None,header=True,origin=ORIGIN):
        body=b"" if data is None else json.dumps(data).encode()
        method="GET" if data is None else "POST"
        req=f"{method} {path} HTTP/1.1\r\nHost: {HOST}\r\nOrigin: {origin}\r\nContent-Type: application/json\r\n"
        req+=("X-Sync: 1\r\n" if header else "")+f"Content-Length: {len(body)}\r\n\r\n"
        sock=MemorySocket(req.encode()+body)
        Handler(sock,("127.0.0.1",2020),self.server)
        resp=http.client.HTTPResponse(MemorySocket(sock.out.getvalue()));resp.begin()
        return resp.status,json.loads(resp.read())

    def test_timeline_uses_confirmed_track_and_never_user_filename(self):
        self.request("/__sync/timeline?track=/etc/passwd")
        self.timeline.read.assert_called_once_with(None)
        self.s.command("settings",options={"pilot":TRACK,"sensitivity":73})
        code,data=self.request("/__sync/timeline?track=other")
        self.assertEqual(code,200)
        self.timeline.read.assert_called_with(TRACK,position=None,sensitivity=73)
        self.s.command("settings",options={"pilot":AUTO})
        self.s.track_smoothness.select(TRACK)
        self.s.update(mode="music",features={"mapped":True,"position":38.4,"_diagnostic":{"track":TRACK}})
        self.assertEqual(self.request("/__sync/state")[1]["preset_track"],TRACK)
        self.request("/__sync/timeline")
        self.timeline.read.assert_called_with(TRACK,position=38.4,sensitivity=73)
        self.s.update(features={"mapped":False})
        self.assertIsNone(self.request("/__sync/state")[1]["timeline_context"])
        self.request("/__sync/timeline")
        self.timeline.read.assert_called_with(None)
        self.radio.api.assert_not_called()

    def test_store_and_apply_after_stop_preserve_pilot_without_radio(self):
        self.s.command("settings",options={"pilot":TRACK})
        cfg=DEFAULT_CONFIG|{"catalog_effect":"auto","room_effects":True}
        code,data=self.request("/__sync/presets",{"op":"save","rev":0,"name":"Cool","settings":cfg,"brightness":3,"track":TRACK})
        self.assertEqual(code,200);self.assertEqual(data["assigned"],"Cool")
        self.s.update(mode="music",features={"mapped":True})
        payload={"settings":cfg,"brightness":3,"expected_pilot":TRACK}
        self.assertEqual(self.request("/__sync/preset-apply",payload)[0],409)
        self.s.update(mode="idle")
        self.assertEqual(self.request("/__sync/preset-apply",payload|{"expected_pilot":OTHER})[0],409)
        code,data=self.request("/__sync/preset-apply",payload)
        self.assertEqual(code,200);self.assertEqual(data["mode"],"idle")
        self.assertEqual(data["settings"]["pilot"],TRACK)
        self.assertEqual(data["settings"]["catalog_effect"],"auto")
        self.assertEqual(data["brightness"],3)
        self.radio.api.assert_not_called()

    def test_auth_and_no_arbitrary_fields(self):
        self.assertEqual(self.request("/__sync/presets",header=False)[0],403)
        self.assertEqual(self.request("/__sync/timeline",origin="https://invalid.example")[0],403)
        self.assertEqual(self.request("/__sync/preset-apply",{"settings":DEFAULT_CONFIG|{"pilot":OTHER},"brightness":3,"expected_pilot":AUTO})[0],400)
        self.assertEqual(self.request("/__sync/presets",{"op":"save","rev":0,"name":"x","settings":DEFAULT_CONFIG,"brightness":2,"track":OTHER})[0],400)
        self.radio.api.assert_not_called()


    def test_ab_and_instruments_are_read_only_and_scoped(self):
        self.server.ab_lab=Mock()
        self.server.ab_lab.handle.return_value={"status":"running","job":"test"}
        self.server.instrument_view=Mock()
        self.server.instrument_view.available.return_value=[TRACK]
        self.server.instrument_view.read.return_value={"status":"ready","track":TRACK}
        data={"op":"start","track":TRACK,"a":"off","b":"auto","radio":"nominal","comparison":"fixed"}
        self.assertEqual(self.request("/__sync/ab-lab",data,header=False)[0],403)
        self.assertEqual(self.request("/__sync/ab-lab",data,origin="https://invalid.example")[0],403)
        self.assertEqual(self.request("/__sync/ab-lab")[0],403)
        code,reply=self.request("/__sync/ab-lab",data)
        self.assertEqual(code,200)
        self.assertEqual(reply["job"],"test")
        self.assertEqual(self.server.ab_lab.handle.call_args.args[0],data)
        self.assertEqual(self.server.ab_lab.handle.call_args.args[1]["ab_smoothness"],0)
        self.assertEqual(self.request("/__sync/instruments",{"op":"catalog"})[1],{"tracks":[TRACK]})
        self.assertEqual(self.request("/__sync/instruments",{"op":"read","track":"/etc/passwd"})[0],400)
        self.server.instrument_view.read.assert_not_called()
        self.assertEqual(self.request("/__sync/instruments",{"op":"read","track":TRACK})[0],200)
        self.server.instrument_view.read.assert_called_with(TRACK,position=None)
        self.s.command("settings",options={"pilot":TRACK})
        self.s.track_smoothness.select(TRACK)
        self.s.update(mode="music",features={"mapped":True,"position":49.0,"_diagnostic":{"track":TRACK}})
        self.request("/__sync/instruments",{"op":"read","track":None})
        self.server.instrument_view.read.assert_called_with(TRACK,position=49.0)
        self.request("/__sync/instruments",{"op":"read","track":OTHER})
        self.server.instrument_view.read.assert_called_with(OTHER,position=None)
        self.radio.api.assert_not_called()

    def test_source_status_read_only_local_and_preview_safe(self):
        result={"status":"Playing","map":"Fixture Artist — Test track","exact_expected":True,"ready":True,"playing":True}
        with patch("music_follow.source_diagnostic",return_value=result) as check:
            self.assertEqual(self.request("/__sync/source-status",header=False)[0],403)
            self.assertEqual(self.request("/__sync/source-status",origin="https://invalid.example")[0],403)
            self.assertEqual(self.request("/__sync/source-status",{})[0],403)
            check.assert_not_called()
            self.assertEqual(self.request("/__sync/source-status"),(200,result));check.assert_called_once_with()
            self.s.proxy=None
            self.assertEqual(self.request("/__sync/source-status")[1]["status"],"Preview");check.assert_called_once_with()
        self.radio.api.assert_not_called()
