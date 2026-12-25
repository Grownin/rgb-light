"""Exercise actual local HTTP dispatch in memory with a fake adapter and temp profile."""
import http.client
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from room_profile import RoomProfile, inherit_previous_layout
from sync import Handler, HOST, ORIGIN


class MemorySocket:
    def __init__(self, data=b""):
        self.data = data
        self.out = BytesIO()

    def makefile(self, *args, **kwargs):
        return BytesIO(self.data)

    def sendall(self, data):
        self.out.write(data)


class RoomTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "profile.json"
        self.store = RoomProfile(self.path)
        self.proxy = Mock()
        self.proxy.api.return_value = "mock-strip"
        self.sync = SimpleNamespace(proxy=self.proxy,device="mock-strip",actions=RLock(),
                                    state=Mock(return_value={"mode":"idle"}))
        self.server = SimpleNamespace(sync=self.sync,room_profile=self.store)

    def request(self, data=None, *, route="/__sync/room-profile", origin=ORIGIN, header=True):
        body=b"" if data is None else json.dumps(data).encode()
        method="GET" if data is None else "POST"
        req=f"{method} {route} HTTP/1.1\r\nHost: {HOST}\r\nOrigin: {origin}\r\nContent-Type: application/json\r\n"
        req+=("X-Sync: 1\r\n" if header else "")+f"Content-Length: {len(body)}\r\n\r\n"
        socket=MemorySocket(req.encode()+body)
        Handler(socket,("127.0.0.1",2020),self.server)
        response=http.client.HTTPResponse(MemorySocket(socket.out.getvalue()))
        response.begin()
        return response.status,json.loads(response.read())

    def test_save_reset_and_state_available_during_music_without_radio(self):
        self.sync.state.return_value={"mode":"music"}
        self.assertEqual(self.request()[1]["boundaries"],[66,133])
        self.assertTrue(self.request()[1]["approximate"])
        self.assertFalse(self.path.exists())
        code,result=self.request({"op":"save","boundaries":[29,152]})
        self.assertEqual(code,200)
        self.assertEqual(result["counts"],{"desk":29,"room":123,"ceiling":48})
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)
        self.assertEqual(RoomProfile(self.path).snapshot(),result)
        self.assertEqual(self.request(route="/__sync/state")[1]["room_profile"],result)
        self.assertEqual(self.request({"op":"reset"})[1]["boundaries"],[66,133])
        self.assertTrue(RoomProfile(self.path).snapshot()["approximate"])
        self.proxy.api.assert_not_called()

    def test_bad_requests_and_mismatched_length_do_not_silently_persist(self):
        for bounds in ([False,10],[2,2],[0,10],[1,200],[10.5,100],[1,50,90]):
            self.assertEqual(self.request({"op":"save","boundaries":bounds})[0],400)
        self.assertEqual(self.request({"op":"save","boundaries":[10,90],"led_count":101})[0],400)
        self.assertEqual(self.request({"op":"save","boundaries":[10,90]},header=False)[0],403)
        self.assertEqual(self.request({"op":"reset"},origin="https://example.invalid")[0],403)
        self.assertFalse(self.path.exists())
        small=RoomProfile(self.path,led_count=83)
        self.assertEqual(small.snapshot()["counts"],{"desk":27,"room":28,"ceiling":28})
        small.set([11,32])
        snapshot=RoomProfile(self.path).snapshot()
        self.assertTrue(snapshot["approximate"])
        self.assertIn("другой длине",snapshot["warning"])
        self.proxy.api.assert_not_called()

    def test_one_quality_control_sample_only_on_explicit_show(self):
        payload={"op":"show","boundaries":[24,167]}
        self.sync.state.return_value={"mode":"music"}
        self.assertEqual(self.request(payload)[0],409)
        self.proxy.api.assert_not_called()
        self.sync.state.return_value={"mode":"idle"}
        self.proxy.api.return_value=None
        self.assertEqual(self.request(payload)[0],409)
        self.proxy.api.assert_called_once_with("status")
        self.proxy.reset_mock()
        self.proxy.api.return_value="mock-strip"
        code,result=self.request(payload)
        self.assertEqual(code,200)
        self.assertEqual(result["runs"],[[24,"#010201"],[143,"#010102"],[33,"#010201"]])
        self.assertEqual([c.args[0] for c in self.proxy.api.call_args_list],["status","diy_upload"])
        pixels=self.proxy.api.call_args.kwargs["pixels"]
        self.assertEqual(len(pixels),200)
        self.assertEqual(set(sum(bytes.fromhex(p[1:])) for p in pixels),{4})
        self.assertEqual(self.request(payload)[0],409)
        self.assertEqual(self.proxy.api.call_count,2)
        self.assertFalse(self.path.exists())

    def test_preview_does_not_touch_radio_or_persist(self):
        self.sync.proxy=None
        self.assertTrue(self.request({"op":"show","boundaries":[58,138]})[1]["preview"])
        self.assertFalse(self.path.exists())
        self.proxy.api.assert_not_called()


    def test_previous_layout_import_once_and_no_old_mutation(self):
        old_path=self.path.with_name("previous.json")
        old=RoomProfile(old_path)
        old.set([38,148])
        original=old_path.read_bytes()
        current=inherit_previous_layout(self.path,old_path)
        self.assertEqual(current.snapshot()["boundaries"],[38,148])
        self.assertEqual(old_path.read_bytes(),original)
        current.set([42,160])
        self.assertEqual(inherit_previous_layout(self.path,old_path).snapshot()["boundaries"],[42,160])
        self.assertEqual(old_path.read_bytes(),original)
