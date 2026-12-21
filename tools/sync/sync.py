"""Add a local screen and PipeWire panel to the UI served by glowmote-proxy."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import webbrowser

from engine import Sync, Proxy
import sources

HERE = Path(__file__).resolve().parent
HOST = "127.0.0.1:8485"
ORIGIN = "http://" + HOST
UI = HERE.parents[1] / "crates" / "glowmote-app" / "ui"


def preview_page():
    # Use the actual controls without loading the main app or its BLE bridge.
    html = (UI / "index.html").read_text()
    start = html.index('<section id="pc-sync"')
    panel = html[start:html.index('</section>', start) + len('</section>')]
    return ('<!doctype html><html lang="ru"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>RGB Light</title><link rel="stylesheet" href="style.css">'
            '<script src="sync.js" defer></script><body><main><h1>RGB Light</h1>'
            + panel + "</main></body></html>").encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status=200):
        self.send(status, "application/json", json.dumps(obj).encode())

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self):
        if self.headers.get("Host") != HOST or self.headers.get("Origin", ORIGIN) != ORIGIN:
            return self.send_json({"error": "Invalid host or origin"}, 403)
        sync = self.server.sync
        path = self.path.split("?", 1)[0]
        body = None
        try:
            if self.command == "POST":
                if (self.headers.get("Origin") != ORIGIN or
                        self.headers.get_content_type() != "application/json"):
                    return self.send_json({"error": "Same-origin JSON required"}, 403)
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= 1_000_000:
                    return self.send_json({"error": "Invalid request length"}, 413)
                body = self.rfile.read(size)
            if path == "/__sync/state" and body is None:
                if self.headers.get("X-Sync") != "1":
                    return self.send_json({"error": "Missing header"}, 403)
                return self.send_json(sync.state())
            if path == "/__sync/monitors" and body is None:
                return self.send_json(sources.outputs())
            if path == "/__sync/action" and body is not None:
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise ValueError("JSON object required")
                sync.command(data.get("op"), data.get("brightness", 2), data.get("monitor"),
                             data.get("settings"))
                return self.send_json(sync.state())
            if not sync.proxy:
                if path in ("/", "/index.html"):
                    return self.send(200, "text/html; charset=utf-8", preview_page())
                if path in ("/sync.js", "/style.css"):
                    mime = "text/javascript" if path.endswith(".js") else "text/css"
                    return self.send(200, mime + "; charset=utf-8", (UI / path[1:]).read_bytes())
                return self.send_json({"error": "Preview only"}, 404)
            # A built-in manual command takes precedence over live sync.
            if body is not None and path not in ("/api/status", "/api/info", "/api/scan_lights"):
                with sync.actions:
                    if sync.state()["mode"] != "idle":
                        sync.stop()
                    result = sync.proxy.request(self.command, self.path, body, timeout=30)
            else:
                result = sync.proxy.request(self.command, self.path, body, timeout=30)
            return self.send(*result)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            return self.send_json({"error": str(exc)[:220]}, 502)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--preview", action="store_true")
    group.add_argument("--binary", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    proxy = None if args.preview else Proxy()
    sync = Sync(proxy)
    child = None
    with ThreadingHTTPServer(("127.0.0.1", 8485), Handler) as server:
        server.sync = sync
        try:
            if proxy:
                child = subprocess.Popen([os.fspath(args.binary.resolve()), "--listen",
                                          "127.0.0.1:8484", "--scan-secs", "10"])
                for _ in range(50):
                    time.sleep(.1)
                    if child.poll() is not None:
                        sys.exit("Glowmote остановился. Проверьте BlueZ и свободен ли порт 8484.")
                    try:
                        proxy.api("status")
                        break
                    except ConnectionRefusedError:
                        continue
                else:
                    sys.exit("Нет ответа от glowmote-proxy")
            print(f"RGB Light: {ORIGIN}   •   выход Ctrl+C", flush=True)
            if not args.no_browser:
                threading.Thread(target=webbrowser.open, args=(ORIGIN,), daemon=True).start()
            while child is None or child.poll() is None:
                server.timeout = .4
                server.handle_request()
        except KeyboardInterrupt:
            pass
        finally:
            try:
                sync.stop()
            finally:
                if child and child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()


if __name__ == "__main__":
    main()
