import http.client
from io import BytesIO
import json
import math
from array import array
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import engine
import sources
import sync


class FakeGlowmote:
    def __init__(self):
        self.calls = []
        self.device = None
        self.sent = threading.Event()

    def api(self, path, **body):
        self.calls.append((path, body))
        if path == "status":
            return self.device
        if path == "scan_lights":
            return [engine.DEVICE]
        if path == "connect":
            assert self.calls[-2][0] == "scan_lights"
            self.device = body["name"]
        if path in ("color", "diy_upload"):
            self.sent.set()

    def request(self, method, path, body, **kwargs):
        if path == "/":
            return 200, "text/html", b"<html><body>Glowmote</body></html>"
        return 200, "application/json", b'{"ok":null}'


class Captures(unittest.TestCase):
    def test_letterbox(self):
        black = bytes(3)
        red = bytes([255, 0, 0])
        self.assertEqual(sources.frame_color(b"P6\n2 2\n255\n" + black + red * 2 + black),
                         (255, 0, 0))

    def test_black_and_whitespace_pixel(self):
        header = b"P6\n1 1\n255\n"
        self.assertEqual(sources.frame_color(header + bytes(3)), (0, 0, 0))
        self.assertEqual(sources.frame_color(header + bytes([10, 32, 160])), (10, 32, 160))
        with self.assertRaises(ValueError):
            sources.frame_color(header + bytes(2))

    def test_sound_and_decay(self):
        s = sources.Spectrum()
        self.assertEqual(s.bands(bytes(1600)), (0, 0, 0))
        tone = array("h", (int(16000 * math.sin(i * math.tau * 80 / 8000))
                           for i in range(800))).tobytes()
        self.assertGreater(max(s.bands(tone)), .5)
        for _ in range(30):
            rgb = s.bands(bytes(1600))
        self.assertEqual(rgb, (0, 0, 0))

    def test_bass(self):
        def tone(hz):
            return array("h", (int(1200 * math.sin(i * math.tau * hz / 8000))
                               for i in range(800))).tobytes()
        self.assertGreater(sources.Spectrum().bands(tone(70))[0],
                           sources.Spectrum().bands(tone(2000))[0])

    def test_screen_args(self):
        with patch("sources.sp.run", return_value=SimpleNamespace(
                stdout=b"P6\n1 1\n255\n\x00\x00\xff", returncode=0)) as run:
            stream = sources.screen(threading.Event(), "DP-1")
            self.assertEqual(next(stream), (0, 0, 255))
            stream.close()
            self.assertEqual(run.call_args.args[0][-3:], ["-o", "DP-1", "-"])

    def test_sink_monitor_only(self):
        with patch("sources.sp.Popen", side_effect=OSError) as popen:
            with self.assertRaises(OSError):
                next(sources.music(threading.Event()))
            self.assertIn("--device=@DEFAULT_MONITOR@", popen.call_args.args[0])


class Commands(unittest.TestCase):
    def setUp(self):
        self.proxy = FakeGlowmote()
        self.s = engine.Sync(self.proxy)
        self.addCleanup(self.s.stop)

    def test_power_and_colors(self):
        for op in ("connect", "red", "green", "off"):
            self.s.command(op)
        self.assertEqual([b for p, b in self.proxy.calls if p == "color"],
                         [dict(rgb="ff0000", brightness=2), dict(rgb="00ff00", brightness=2)])
        self.assertEqual(self.proxy.calls[-1], ("power", {"on": False}))
        self.assertEqual(sum(p == "connect" for p, _ in self.proxy.calls), 1)

    def test_not_found(self):
        with patch.object(self.proxy, "api", side_effect=[None, []]) as api:
            with self.assertRaises(RuntimeError):
                self.s.command("red")
            self.assertEqual(api.call_count, 2)

    def test_dark_channels(self):
        self.assertEqual(engine.for_glowmote((1, 95, 232), 2), (0, 95, 232))

    def test_wrong_device(self):
        self.proxy.device = "ISP-OTHER"
        with self.assertRaises(RuntimeError):
            self.s.command("red")
        self.assertEqual(self.proxy.calls, [("status", {})])

    def test_invalid_values(self):
        for level in (0, 4, -1, 2.3, True, "2"):
            with self.assertRaises(ValueError):
                self.s.command("red", level)
        self.assertFalse(self.proxy.calls)

    def test_idle_capture_and_stop(self):
        def stream(stop):
            yield (1, .5, 0)
            stop.wait(3)
        with patch("sources.music", stream):
            self.s.command("classic")
            self.assertTrue(self.proxy.sent.wait(1))
            self.s.command("off")
            self.assertEqual(self.s.state()["mode"], "idle")
            self.assertEqual(self.proxy.calls[-1], ("power", {"on": False}))

    def test_timeout(self):
        self.s._last_seen -= 30
        with patch("sources.music", return_value=iterable([(.2, .2, .2)])):
            self.s.run("classic", None, threading.Event())
        self.assertEqual(self.proxy.calls, [])

    def test_rate_limit_and_disconnect(self):
        self.proxy.device = engine.DEVICE
        with patch("sources.music", return_value=iterable([(.8, 0, 0), (0, 1, 0)])):
            self.s.run("classic", None, threading.Event())
        self.assertEqual(sum(p == "diy_upload" for p, _ in self.proxy.calls), 1)
        self.proxy.device = None
        with patch("sources.music", return_value=iterable([(0, 0, 1)])):
            self.s.run("classic", None, threading.Event())
        self.assertIn("соединение", self.s.state()["message"])
        self.assertEqual(sum(p == "diy_upload" for p, _ in self.proxy.calls), 1)


def iterable(items):
    yield from items


class MemorySocket:
    def __init__(self, payload):
        self.input = BytesIO(payload)
        self.out = BytesIO()

    def makefile(self, *_):
        return self.input

    def sendall(self, data):
        self.out.write(data)


class Web(unittest.TestCase):
    def request(self, url="/", obj=None, origin=sync.ORIGIN, preview=False):
        body = b"" if obj is None else json.dumps(obj).encode()
        req = (f"{'POST' if obj else 'GET'} {url} HTTP/1.1\r\nHost: {sync.HOST}\r\n"
               f"Origin: {origin}\r\nContent-Type: application/json\r\n"
               f"Content-Length: {len(body)}\r\nX-Sync: 1\r\n\r\n").encode()
        sock = MemorySocket(req + body)
        service = SimpleNamespace(sync=engine.Sync(None if preview else FakeGlowmote()))
        sync.Handler(sock, ("127.0.0.1", 1234), service)
        reply = http.client.HTTPResponse(MemorySocket(sock.out.getvalue()))
        reply.begin()
        return reply.status, reply.read()

    def test_html_and_panel(self):
        status, data = self.request()
        self.assertEqual(status, 200)
        self.assertIn(b'id="pc-sync"', data)
        self.assertIn(b'id="panel-diy"', data)
        self.assertIn(b'/tauri-shim.js',data)
        self.assertLess(data.index(b'/tauri-shim.js'),data.index(b'/main.js'))
        code,bridge=self.request("/tauri-shim.js")
        self.assertEqual(code,200)
        self.assertIn(b"window.__TAURI__",bridge)
        page = self.request("/", preview=True)[1]
        self.assertIn(b'src="/sync.js"', page)
        self.assertIn("Музыка".encode(), page)
        self.assertIn(b"/__sync/", self.request("/sync.js", preview=True)[1])
        self.assertNotIn(b'main.js', page)
        self.assertNotIn(b'tauri-shim.js', page)
        self.assertEqual(self.request("/tauri-shim.js",preview=True)[0],404)

    def test_full_local_terminal_panel_keeps_firmware_controls_and_css(self):
        old=b'<html><body><p>Original firmware controls</p><section id="pc-sync" hidden><div id="sync-swatch"></div></section></body></html>'
        with patch.object(FakeGlowmote,"request",return_value=(200,"text/html",old)):
            code,page=self.request()
        self.assertEqual(code,200)
        self.assertNotIn(b'Original firmware controls',page)
        self.assertIn(b'id="panel-diy"',page)
        self.assertIn(b'id="panel-scenes"',page)
        self.assertIn(b'id="sync-composition-swatch"',page)
        self.assertIn(b'id="sync-color-separation"',page)
        self.assertEqual(page.count(b'id="sync-swatch"'),1)
        self.assertIn(b'.sync-preview-bar',self.request("/style.css")[1])

    def test_preview(self):
        self.assertTrue(json.loads(self.request("/__sync/state", preview=True)[1])["preview"])
        self.assertEqual(self.request("/api/power", {"on": True}, preview=True)[0], 404)

    def test_origin_and_action(self):
        self.assertEqual(self.request("/__sync/action", {"op":"red"}, "https://example.net")[0], 403)
        status, body = self.request("/__sync/action", {"op":"green"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["color"], "00ff00")


if __name__ == "__main__":
    unittest.main()
