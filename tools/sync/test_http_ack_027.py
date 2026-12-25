"""Decoding and telemetry in the real Python Proxy shape; no socket, audio or BLE."""
import json
import unittest
from unittest.mock import Mock, patch

from engine import Proxy
from telemetry import ObservedProxy,Telemetry

P=("#010102",)*100+("#010201",)*100
Q=("#020103",)*100+("#020301",)*100
class HttpAck(unittest.TestCase):
    def setUp(self):
        self.clock=200.
        self.telemetry=Telemetry(clock=lambda:self.clock)
        self.telemetry.start()
        self.adapter=Proxy()
        self.obs=ObservedProxy(self.adapter,self.telemetry,{"map_epoch":4},3)

    def serve(self,oid,latency,*,status=200,endpoint="diy_upload",**params):
        def answer(*args,**kwargs):
            self.clock+=latency
            return status,"application/json",json.dumps(oid).encode()
        with patch.object(self.adapter,"request",side_effect=answer) as request:
            result=self.obs.api(endpoint,**params)
            request.assert_called_once()
            return result

    def test_bulk_http_unit_is_real_ack_and_recovery_span_survives(self):
        self.assertIsNone(self.serve({"ok":None},.206,pixels=P))
        self.assertIsNone(self.serve({"ok":None},.220,pixels=Q))
        self.clock+=.299
        self.assertEqual(self.serve({"ok":"DOOD"},.090,endpoint="diy_fill",leds=200,rgb="020301",brightness=3),"DOOD")
        state=self.telemetry.snapshot()
        self.assertEqual(state["transport_ack"]["buckets"]["bulk_1"]["n"],2)
        self.assertEqual(state["transport_ack"]["buckets"]["fill_bulk_delayed"]["n"],1)
        self.assertEqual(state["ack_spans"]["completed"]["same_geometry"]["at_least_ms"]["500"]["n"],1)
        self.assertEqual(state["transport_ack"]["unknown_transactions"],0)

    def test_null_or_false_fill_are_not_ack_and_break_evidence(self):
        self.serve({"ok":None},.206,pixels=P)
        self.assertFalse(self.serve({"ok":False},.09,endpoint="diy_fill",leds=200,rgb="010201",brightness=3))
        self.assertEqual(self.telemetry.snapshot()["transport_ack"]["buckets"],{})
        self.assertEqual(self.telemetry.snapshot()["transport_ack"]["unknown_transactions"],1)
        self.assertIsNone(self.serve({"ok":None},.09,endpoint="diy_fill",leds=200,rgb="010201",brightness=3))
        self.assertEqual(self.telemetry.snapshot()["transport_ack"]["unknown_transactions"],2)

    def test_missing_invalid_or_timed_out_response_never_confirms(self):
        for x in ({}, {"error":"not acknowledged"}):
            with self.assertRaises(RuntimeError):
                self.serve(x,.25,pixels=P)
        with self.assertRaises(RuntimeError):
            self.serve({"ok":None},.25,status=503,pixels=P)
        for malformed in (b"",b"not json"):
            with patch.object(self.adapter,"request",return_value=(200,"application/json",malformed)):
                with self.assertRaises(ValueError):
                    self.obs.api("diy_upload",pixels=P)
        with patch.object(self.adapter,"request",side_effect=TimeoutError("test")):
            with self.assertRaises(TimeoutError):
                self.obs.api("diy_upload",pixels=P)
        self.assertIsNone(self.telemetry.snapshot()["last_ack"])
        self.assertEqual(self.telemetry.snapshot()["transport_ack"]["buckets"],{})

    def test_simulated_null_is_not_accepted_by_an_unknown_client(self):
        mock=Mock()
        mock.api.return_value=None
        def unknown(*args,**kwargs):
            self.clock+=.205
        mock.api.side_effect=unknown
        ObservedProxy(mock,self.telemetry,{"map_epoch":4},3).api("diy_upload",pixels=P)
        self.assertEqual(self.telemetry.snapshot()["transport_ack"]["buckets"],{})
