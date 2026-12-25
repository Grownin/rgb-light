"""Actual palette HTTP dispatch with fake link/state, temporary observations only."""
import http.client
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from optical_calibration import OpticalCalibration
from sync import Handler, HOST, ORIGIN


class MemorySocket:
    def __init__(self, data=b""):
        self.data, self.out=data, BytesIO()
    def makefile(self,*args,**kwargs):
        return BytesIO(self.data)
    def sendall(self,data):
        self.out.write(data)


class OpticalTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"optical.json"
        self.now=50.
        self.optical=OpticalCalibration(self.path,lambda:self.now)
        self.proxy=Mock()
        self.proxy.api.return_value="mock-strip"
        self.sync=SimpleNamespace(proxy=self.proxy,device="mock-strip",actions=RLock(),
                                  state=Mock(return_value={"mode":"idle"}),command=Mock())
        self.server=SimpleNamespace(sync=self.sync,optical=self.optical)
        clock=patch("sync.time.monotonic",lambda:self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def request(self, route="/__sync/optical-calibration", body=None, *, origin=ORIGIN, header=True):
        data=b"" if body is None else json.dumps(body).encode()
        req=(f"{'GET' if body is None else 'POST'} {route} HTTP/1.1\r\nHost: {HOST}\r\nOrigin: {origin}\r\n"
             f"Content-Type: application/json\r\nContent-Length: {len(data)}\r\n"+
             ("X-Sync: 1\r\n" if header else "")+"\r\n").encode()
        sock=MemorySocket(req+data)
        Handler(sock,("127.0.0.1",4020),self.server)
        reply=http.client.HTTPResponse(MemorySocket(sock.out.getvalue()))
        reply.begin()
        return reply.status,json.loads(reply.read())

    def show(self,view="a",brightness=2):
        return self.request("/__sync/palette-test",dict(transition="green-blue",brightness=brightness,view=view))

    def record(self, token, seen=None, rating="yes"):
        return self.request(body={"op":"save","sample_id":token,"rating":rating,
                                  "seen":seen if seen is not None else [{"color":"#367dbc","name":"синий"}]})

    def test_fill_exact_request_and_manual_report_update_clear_no_radio(self):
        status,reply=self.show("b",3)
        self.assertEqual(status,200)
        self.assertEqual(reply["sample"]["route"],"diy_fill")
        self.assertEqual(reply["sample"]["payload"],{"rgb":"000007","brightness":3,"leds":200})
        self.assertEqual(self.proxy.api.call_args.kwargs,reply["sample"]["payload"])
        ticket=reply["sample_id"]
        self.assertEqual(self.record(ticket)[0],200)
        changed=self.record(ticket,[{"color":"#4661a9","name":"сине-фиолетовый"}],"weak")[1]
        self.assertEqual(len(changed["records"]),1)
        row=changed["records"][0]
        self.assertEqual(row["rating"],"weak")
        self.assertEqual(row["seen"][0]["color"],"#4661a9")
        self.assertEqual(self.path.stat().st_mode&0o777,0o600)
        self.assertEqual(OpticalCalibration(self.path).snapshot()["records"],[row])
        self.assertEqual(self.request(body={"op":"clear","id":row["id"]})[1]["records"],[])
        self.assertEqual([c.args[0] for c in self.proxy.api.call_args_list],["status","diy_fill"])

    def test_gradient_preserves_payload_separate_route_and_cooldown(self):
        _,fill=self.show("a")
        self.assertEqual(self.record(fill["sample_id"])[0],200)
        self.assertEqual(self.show("gradient")[0],409)
        self.now+=1.3
        _,pair=self.show("gradient")
        sample=pair["sample"]
        self.assertEqual(sample["route"],"diy_upload")
        self.assertEqual(sample["codes"],["#000500","#000005"])
        self.assertEqual([c for n,c in sample["payload"]["runs"] for _ in range(n)],
                         self.proxy.api.call_args.kwargs["pixels"])
        seen=[{"color":"#2ab486","name":""},{"color":None,"name":""}]
        self.assertEqual(self.record(fill["sample_id"])[0],409)
        self.assertEqual(self.record(pair["sample_id"],seen,"unrated")[0],200)
        self.assertEqual(len(self.request()[1]["records"]),2)
        self.assertEqual(self.record(pair["sample_id"],[{"color":"red","name":""}]*2)[0],400)
        self.assertEqual(self.request(origin="https://example.invalid")[0],403)
        self.assertEqual(self.request(header=False)[0],403)

    def test_preview_failed_or_expired_ack_cannot_be_logged(self):
        self.sync.proxy=None
        _,preview=self.show()
        self.assertTrue(preview["preview"])
        self.assertNotIn("sample_id",preview)
        self.assertEqual(self.record("unused")[0],409)
        self.sync.proxy=self.proxy
        _,first=self.show()
        self.now+=2
        self.proxy.api.side_effect=["mock-strip",RuntimeError("no ACK")]
        self.assertEqual(self.show("b")[0],502)
        self.assertEqual(self.record(first["sample_id"])[0],409)
        self.proxy.api.side_effect=None
        self.now+=2
        _,second=self.show()
        self.now+=179
        self.assertEqual(self.show()[1]["sample_id"],second["sample_id"])
        self.now+=2
        self.assertEqual(self.record(second["sample_id"])[0],409)
        self.assertFalse(self.path.exists())
        historical=self.request()[1]["historical"]
        self.assertIsNone(historical["brightness"])
        self.assertEqual(historical["runs"],[[47,"#010201"],[64,"#010102"],[89,"#010201"]])

    def test_restart_or_sync_action_cannot_reuse_old_ticket(self):
        _,reply=self.show()
        token=reply["sample_id"]
        self.assertTrue(self.request("/__sync/action",{"op":"stop"})[0]==200)
        self.assertEqual(self.record(token)[0],409)
        self.server.optical=OpticalCalibration(self.path,lambda:self.now)
        self.assertEqual(self.record(token)[0],409)
