"""Add a local screen and PipeWire panel to the UI served by glowmote-proxy."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import re
import secrets
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import webbrowser

from engine import Sync, Proxy
from profile_paths import DATA_HOME
from timeline_view import TimelineView
from terminal_theme import KittyTheme
from preset_store import PresetStore, PROFILE as PRESET_PROFILE, _preset as validated_preset
from palette_test import sample as palette_sample
from optical_calibration import OpticalCalibration, StaleSample, command_sample, inherit_color_test
from room_profile import RoomProfile, calibration_sample, inherit_previous_layout
from transport_manual import (ManualTransport, PROFILE as MANUAL_TRANSPORT_PROFILE,
                              LEDS as TRANSPORT_LEDS, HOLD_S as TRANSPORT_HOLD_S, MAX_GAP_S as TRANSPORT_MAX_GAP_S,
                              request as transport_request, sample as transport_sample)
from controller_probe import (DeferredBridge, ProbeLab, PROFILE as CONTROLLER_PROBE_PROFILE,
                              validate as probe_request, geometry as probe_geometry,
                              payload as probe_payload)
import sources

HERE = Path(__file__).resolve().parent
HOST = "127.0.0.1:8815"
ORIGIN = "http://" + HOST
UI = HERE.parents[1] / "crates" / "glowmote-app" / "ui"


def with_palette_panel(page):
    panel = (UI / "palette-test.html").read_text(encoding="utf-8")
    for marker in ("<!--TERMINAL_CALIBRATION_PANEL-->", "<!-- terminal-calibration -->"):
        if marker in page:
            return page.replace(marker, panel, 1)
    # Compatible while the new layout is being assembled.
    start = page.find('<section id="pc-sync"')
    index = page.find("</section>", start) if start >= 0 else -1
    return page if index < 0 else page[:index] + panel + page[index:]


def ui_page(preview=False):
    # Full independent UI; Rust binary and existing /api remain unchanged.
    page = with_palette_panel((UI / "index.html").read_text(encoding="utf-8"))
    if preview:
        page = re.sub(r'<script[^>]*src="(?:/)?main[.]js"[^>]*></script>', "", page)
        page = re.sub(r"<body(\s[^>]*)?>", lambda m: '<body data-preview="true"' + (m.group(1) or "") + ">", page, count=1)
    else:
        # The embedded Rust index previously injected this bridge automatically.
        # Full local HTML must also install it before native main.js evaluates.
        page = page.replace('<script src="/main.js"', '<script src="/tauri-shim.js"></script>\n  <script src="/main.js"', 1)
    return page.encode("utf-8")


def preview_page():
    return ui_page(preview=True)


STATIC_UI = {
    "/style.css": "text/css; charset=utf-8",
    "/sync.js": "text/javascript; charset=utf-8",
    "/main.js": "text/javascript; charset=utf-8",
    "/palette-test.js": "text/javascript; charset=utf-8",
    "/controller-probe.js": "text/javascript; charset=utf-8",
    "/terminal-shell.js": "text/javascript; charset=utf-8",
    "/timeline.js": "text/javascript; charset=utf-8",
    "/presets.js": "text/javascript; charset=utf-8",
    "/ab-lab.js": "text/javascript; charset=utf-8",
    "/instrument-lab.js": "text/javascript; charset=utf-8",
    "/effect-preview.js": "text/javascript; charset=utf-8",
    "/rgb-light.svg": "image/svg+xml",
}


def context_for_state(state):
    """Read-only view model: no stale Auto identity or fabricated playhead."""
    settings = state.get("settings") or {}
    features = state.get("features") or {}
    choices = (state.get("choices") or {}).get("pilot") or ()
    manual = settings.get("pilot")
    is_c = lambda key: isinstance(key,str) and key.startswith("C · AI · ") and key in choices
    diag = features.get("_diagnostic") or {}
    actual = diag.get("track")
    confirmed = (state.get("mode") == "music" and features.get("mapped") is True
                 and is_c(actual) and actual == (state.get("track_smoothness") or {}).get("track"))
    pos = features.get("position")
    position = float(pos) if confirmed and type(pos) in (int,float) and math.isfinite(pos) and pos>=0 else None
    track = actual if confirmed else manual if is_c(manual) else None
    if track is None:
        return None, None
    return track, {"track":track,"position_s":position,"sensitivity":settings.get("sensitivity",50)}


def enriched_state(server):
    state = server.sync.state()
    profile = getattr(server,"room_profile",None)
    if profile is not None:
        state["room_profile"] = profile.snapshot()
    theme = getattr(server,"terminal_theme",None)
    if theme is not None:
        state["terminal_theme"] = theme.snapshot()
    track, timeline = context_for_state(state)
    state["preset_track"] = track
    state["timeline_context"] = timeline
    return state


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

    def invalidate_optical(self):
        store = getattr(self.server,"optical",None)
        if store is not None:
            store.invalidate()

    def test_palette(self, sync, data):
        named = type(data) is dict and set(data) == {"probe"}
        if named:
            from palette_test import make_probe, wire_arguments
            room=getattr(self.server,"room_profile",None)
            profile=room.snapshot() if room is not None else None
            if isinstance(data["probe"],str) and data["probe"].startswith("bulk-") and (
                    not profile or profile.get("approximate") or profile.get("warning")):
                raise ValueError("Сначала сохрани реальные границы комнаты")
            sample=make_probe(data["probe"],boundaries=tuple(profile["boundaries"]) if profile else None,
                              led_count=profile["led_count"] if profile else 200)
            view=sample["view"]
            endpoint,kwargs=wire_arguments(sample)
            result={"ends":sample["codes"],"brightness":sample["brightness"],"view":view,"sample":sample}
            key=None  # a new explicitly clicked probe is independent evidence
        else:
            if type(data) is not dict or set(data) != {"transition","brightness","view"}:
                raise ValueError("Выбери пару и способ показа")
            view = data["view"]
            if view not in ("gradient","a","b"):
                raise ValueError("Неизвестный способ показа")
            ends, pixels = palette_sample(data["transition"], data["brightness"])
            sample = command_sample(data["transition"],data["brightness"],view,ends,pixels)
            result = {"ends":ends, "brightness":data["brightness"], "view":view, "sample":sample}
            key = (data["transition"],data["brightness"],view)
            endpoint,kwargs=("diy_upload",{"pixels":pixels}) if view=="gradient" else (
                "diy_fill",{"leds":len(pixels),"rgb":ends[0 if view=="a" else 1][1:],"brightness":data["brightness"]})
        optical = getattr(self.server,"optical",None)
        with sync.actions:
            if named and sample.get("geometry",{}).get("layout") in ("aba","bab"):
                current=room.snapshot() if room is not None else {}
                if current.get("approximate",True) or current.get("warning") or (
                    current.get("boundaries")!=sample["geometry"]["boundaries"] or current.get("led_count")!=sample["geometry"]["led_count"]):
                    return self.send_json({"error":"Границы изменились. Покажи образец снова."},409)
            thread = getattr(sync,"_thread",None)
            if sync.state()["mode"] != "idle" or (thread is not None and thread.is_alive()):
                return self.send_json({"error":"Останови «Музыку» кнопкой «Стоп» перед тестом"},409)
            if not sync.proxy:
                return self.send_json(result | {"preview":True})
            if key is not None and self.server.__dict__.get("palette_last") == key:
                ticket = optical.active() if optical is not None else {}
                if optical is None or ticket.get("sample") == sample:
                    return self.send_json(result | ticket | {"unchanged":True})
            last = self.server.__dict__.get("palette_ack_at")
            if last is not None and time.monotonic()-last < 1.25:
                return self.send_json({"error":"Подожди секунду перед следующим образцом"},409)
            if sync.proxy.api("status") != sync.device:
                return self.send_json({"error":"Сначала подключи ленту вручную. Тест сам не подключается."},409)
            self.invalidate_optical()
            self.server.palette_last = None
            before = self.server.palette_ack_at = time.monotonic()
            sync.proxy.api(endpoint,**kwargs)
            after = time.monotonic()
            # Optical samples are not transport calibration for zones12.
            self.server.palette_last = key
            self.server.palette_ack_at = after
            ticket = (optical.acknowledge(sample,controller=sync.device,ack_ms=round((after-before)*1000,2))
                      if named else optical.acknowledge(sample)) if optical is not None else {}
            return self.send_json(result | ticket)

    def optical_candidates(self,optical,sync):
        room=getattr(self.server,"room_profile",None)
        snapshot=room.snapshot() if room is not None else {}
        if snapshot.get("approximate",True) or snapshot.get("warning"):
            return []
        return [pair for pair in optical.pair_candidates(sync.device)
                if pair.get("boundaries")==snapshot.get("boundaries") and pair.get("led_count")==snapshot.get("led_count")]

    def optical_snapshot(self, optical, sync):
        data=optical.snapshot()
        palette=getattr(self.server,"optical_palette",None)
        if palette is not None:
            candidates=self.optical_candidates(optical,sync)
            data.update(candidates=candidates,palette=palette.snapshot(candidates))
        return data

    def manual_transport(self, sync):
        store = getattr(self.server, "manual_transport", None)
        if store is None or store.device != sync.device:
            # Only the actual production adapter can write measured evidence.
            store = ManualTransport(sync.device, MANUAL_TRANSPORT_PROFILE if type(sync.proxy) is Proxy else None)
            self.server.manual_transport = store
        return store

    def forget_manual_bulk(self):
        store = getattr(self.server, "manual_transport", None)
        if store is not None:
            store.last_bulk = None

    def test_transport(self, sync, data=None):
        if data is not None:
            op, runs = transport_request(data)
        with sync.actions:
            if data is None:
                store = self.manual_transport(sync)
                return self.send_json(store.snapshot(time.monotonic(), time.time(),
                                                     getattr(self.server, "palette_ack_at", None))
                                      | {"preview": not bool(sync.proxy)})
            thread = getattr(sync,"_thread",None)
            if sync.state()["mode"] != "idle" or (thread is not None and thread.is_alive()):
                return self.send_json({"error":"Сначала нажми «Стоп». Замер не прерывает музыку сам."},409)
            if not sync.proxy:
                if op == "recover":
                    return self.send_json({"error":"В предпросмотре нет предыдущего ACK."},409)
                view, _ = transport_sample(op, runs, 0)
                return self.send_json(view | {"preview": True, "recorded": False})
            room = getattr(self.server, "room_profile", None)
            geometry = room.snapshot() if room is not None else {}
            if (geometry.get("led_count") != TRANSPORT_LEDS or geometry.get("approximate", True)
                    or geometry.get("warning")):
                return self.send_json({"error":"Нужен сохранённый профиль ленты на 200 LED."},409)
            store = self.manual_transport(sync)
            shared_last = getattr(self.server, "palette_ack_at", None)
            now = time.monotonic()
            if shared_last is not None and now - shared_last < TRANSPORT_HOLD_S:
                return self.send_json({"error":"Выдержи минимум 1,25 с после предыдущего образца."},409)
            previous = store.previous(now, shared_last)
            if op == "recover" and previous is None:
                return self.send_json({"error":"Сначала покажи bulk-рисунок. Возврат возможен до 2 минут после ACK."},409)
            if sync.proxy.api("status") != sync.device:
                store.last_bulk = None
                return self.send_json({"error":"Сначала подключи ленту вручную. Панель сама не подключает."},409)
            self.invalidate_optical()
            self.server.palette_last = None
            phase = store.phase if op != "recover" else previous[2]
            view, (endpoint, kwargs) = transport_sample(op, runs, phase, previous[0] if op == "recover" else None)
            store.last_bulk = None
            before = self.server.palette_ack_at = time.monotonic()
            gap = before - previous[1] if op == "recover" else None
            if gap is not None and gap > TRANSPORT_MAX_GAP_S:
                self.server.palette_ack_at = shared_last
                return self.send_json({"error":"ACK предыдущего bulk уже слишком старый."},409)
            try:
                ack = sync.proxy.api(endpoint, **kwargs)
                if ((endpoint == "diy_fill" and (type(ack) is not str or not ack))
                        or (endpoint == "diy_upload" and ack is not None)):
                    raise RuntimeError("Контроллер не подтвердил ожидаемый тип команды. Замер не записан.")
            finally:
                after = self.server.palette_ack_at = time.monotonic()
            store.phase = 1 - phase
            if op == "bulk":
                store.last_bulk = (runs, after, phase)
            wall = time.time()
            recorded = store.add(view["key"], after-before, gap, wall)
            return self.send_json(view | store.snapshot(after,wall,after) |
                                  {"preview":False, "recorded":recorded, "ack_ms":round((after-before)*1000,1),
                                   "gap_from_bulk_ack_ms":round(gap*1000,1) if gap is not None else None})

    def controller_probe(self, sync, data=None):
        if data is not None:
            op, choice = probe_request(data)
        bridge = getattr(self.server,"deferred_bridge",None)
        if data is not None and op=="abort":
            if bridge is None or not bridge.abort():
                return self.send_json({"error":"Нет активной пробы для отмены."},409)
            return self.send_json({"cancel_requested":True})
        with sync.actions:
            store = getattr(self.server,"controller_probe_lab",None)
            if store is None or store.device != sync.device:
                store = ProbeLab(sync.device,CONTROLLER_PROBE_PROFILE if type(sync.proxy) is Proxy else None)
                self.server.controller_probe_lab = store
            room = getattr(self.server,"room_profile",None)
            bounds = probe_geometry(room.snapshot() if room is not None else {})
            shared = getattr(self.server,"palette_ack_at",None)
            now = time.monotonic()
            thread = getattr(sync,"_thread",None)
            idle = sync.state()["mode"]=="idle" and (thread is None or not thread.is_alive())
            def snapshot(at, shared_ack):
                from audition_cues_0210 import public as audition_public
                last=getattr(self.server,"accent_audition_at",None)
                wait=max(0,round((last+2-at)*1000)) if last is not None else 0
                return store.snapshot(at,shared_ack,bounds,not bool(sync.proxy),idle) | {
                    "deferred_available":bridge is not None,"native_return_available":bridge is not None,
                    "audition":audition_public(),"audition_wait_ms":wait,
                    "audition_available":bridge is not None}
            if data is None:
                return self.send_json(snapshot(now,shared))
            if not idle:
                return self.send_json({"error":"Сначала нажми «Стоп». Проба не прерывает музыку сама."},409)
            if not sync.proxy:
                return self.send_json({"error":"В предпросмотре нет контроллера и ACK."},409)
            if bounds is None:
                return self.send_json({"error":"Нужна подтверждённая карта на 200 LED."},409)
            if op=="observe":
                if not store.current(now,shared,bounds):
                    return self.send_json({"error":"После этой пробы уже была другая команда."},409)
                return self.send_json(snapshot(now,shared) | {"trial":store.observe(choice)})
            if shared is not None and now-shared<TRANSPORT_HOLD_S:
                return self.send_json({"error":"Выдержи 1,25 с после предыдущего ACK."},409)
            if op!="baseline" and not store.usable(now,shared,bounds):
                return self.send_json({"error":"Сначала явно покажи базовый рисунок 100/100."},409)
            marks = store.pixel_slots
            cue=None;dark=None
            if op in ("accent_audition","accent_short_audition"):
                last=getattr(self.server,"accent_audition_at",None)
                if last is not None and now-last<2:
                    return self.send_json({"error":"Выдержи две секунды после предыдущей пробы."},409)
                if bridge is None or marks!=set() or store.active["kind"]!="baseline":
                    return self.send_json({"error":"Нужна свежая база 100/100 без правок; проба отдельно от музыки."},409)
                from audition_cues_0210 import verify as verify_audition
                cue,dark=verify_audition(choice)
                from neural_map import PREFIX
                if PREFIX+cue["track"] not in sync.pilot_choices:
                    return self.send_json({"error":"Точная карта C больше не доступна."},409)
            return_baseline=(op=="native" and choice in (1,7) and marks==set()
                             and store.active["kind"]=="baseline")
            if op=="native_return":
                if bridge is None or not store.return_ready(now,shared,bounds) or store.active["id"]!=choice:
                    return self.send_json({"error":"Сначала свежая база без правок, стиль 1 или 7 и визуальное подтверждение."},409)
                choice=store.active["style"]
            if op=="pixel" and (marks is None or choice in marks):
                return self.send_json({"error":"Для каждого LED нужен свободный слот на базовом рисунке 100/100."},409)
            if op in ("deferred","deferred_pattern") and bridge is None:
                return self.send_json({"error":"В этой сборке приватная проба недоступна."},503)
            if op in ("deferred","deferred_pattern") and marks != set():
                return self.send_json({"error":"Нужен базовый рисунок 100/100 без правок."},409)
            if sync.proxy.api("status") != sync.device:
                store.reset_chain()
                return self.send_json({"error":"Подключи нужную ленту вручную; проба не подключается."},409)
            if op in ("accent_audition","accent_short_audition"):
                endpoint,kwargs,descriptor=op,{},{"kind":op,"route":"private_"+op,"cue":cue}
            else:
                endpoint, kwargs, descriptor = probe_payload(op,choice,bounds)
            self.invalidate_optical()
            self.forget_manual_bulk()
            self.server.palette_last = None
            # Invalidate even on timeout: the controller may have accepted an unconfirmed write.
            store.reset_chain()
            before = self.server.palette_ack_at = time.monotonic()
            try:
                if op in ("deferred","deferred_pattern"):
                    from controller_probe import deferred_ack
                    if op=="deferred_pattern":
                        descriptor |= deferred_ack(bridge.run(choice),choice)
                    else:
                        descriptor |= deferred_ack(bridge.run())
                elif op in ("accent_audition","accent_short_audition"):
                    from controller_probe import accent_audition_ack
                    short=op=="accent_short_audition"
                    result=bridge.accent_short_audition(dark) if short else bridge.accent_audition(dark,cue["manual_hold_ms"])
                    descriptor |= accent_audition_ack(result,cue,short=short)
                elif op=="native_return":
                    from controller_probe import native_return_ack
                    descriptor |= native_return_ack(bridge.native_return(choice),choice)
                else:
                    ack = sync.proxy.api(endpoint,**kwargs)
                    if not (ack is None if op=="baseline" else type(ack) is str and bool(ack)):
                        raise RuntimeError("Контроллер не подтвердил пробу.")
                    if op=="native":
                        descriptor["return_ready"]=bool(return_baseline and ack=="SGLS")
            finally:
                after = self.server.palette_ack_at = time.monotonic()
                if op in ("accent_audition","accent_short_audition"):self.server.accent_audition_at=after
            pixels = set() if op=="baseline" else marks|{choice} if op=="pixel" else None
            trial = store.confirmed(descriptor,duration=after-before,after=after,wall=time.time(),
                                    bounds=bounds,pixels=pixels)
            if op in ("deferred","deferred_pattern") and trial["deferred"]["connection_retired"]:
                store.reset_chain()
            return self.send_json(snapshot(after,after) | {"trial":trial})

    def forget_controller_probe(self):
        store = getattr(self.server,"controller_probe_lab",None)
        if store is not None:
            store.reset_chain()

    def show_room_boundaries(self, sync, profile, boundaries):
        runs, pixels = calibration_sample(boundaries, profile.led_count)
        result = {"led_count":profile.led_count,"runs":runs}
        with sync.actions:
            thread = getattr(sync, "_thread", None)
            if sync.state()["mode"] != "idle" or (thread is not None and thread.is_alive()):
                return self.send_json({"error":"Сначала нажми «Стоп». Карта не останавливает музыку."},409)
            if sync.proxy is None:
                return self.send_json(result | {"preview":True})
            if time.monotonic() - getattr(self.server, "palette_ack_at", -1000) < 1.25:
                return self.send_json({"error":"Подожди перед следующим неподвижным образцом"},409)
            if sync.proxy.api("status") != sync.device:
                return self.send_json({"error":"Сначала подключи ленту вручную"},409)
            self.invalidate_optical()
            self.server.palette_ack_at = time.monotonic()
            self.server.palette_last = None
            # One explicit static drawing via the existing transport. It can
            # reconnect a cached link lost after status; no connect/scan here.
            sync.proxy.api("diy_upload", pixels=pixels)
            self.server.palette_ack_at = time.monotonic()
            return self.send_json(result | {"preview":False})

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
                max_size = {"/__sync/controller-probe":192,"/__sync/transport-test":128,"/__sync/room-profile":256,"/__sync/optical-calibration":2048,"/__sync/presets":65536,"/__sync/preset-apply":4096,"/__sync/ab-lab":8192,"/__sync/instruments":2048}.get(path,1_000_000)
                if not 0 <= size <= max_size:
                    return self.send_json({"error": "Invalid request length"}, 413)
                body = self.rfile.read(size)
            if path == "/__sync/state" and body is None:
                if self.headers.get("X-Sync") != "1":
                    return self.send_json({"error": "Missing header"}, 403)
                return self.send_json(enriched_state(self.server))
            if path == "/__sync/source-status":
                if self.command!="GET" or body is not None or self.headers.get("X-Sync")!="1":
                    return self.send_json({"error":"Только чтение состояния music CLI"},403)
                if sync.proxy is None:return self.send_json({"status":"Preview","ready":False,"map":None,"playing":False,"exact_expected":False})
                from music_follow import source_diagnostic
                return self.send_json(source_diagnostic())
            if path == "/__sync/effect-preview":
                if self.command!="GET" or body is not None or self.headers.get("X-Sync")!="1":
                    return self.send_json({"error":"Только локальная диагностика без команд"},403)
                view=getattr(self.server,"effect_preview",None)
                if view is None:
                    return self.send_json({"error":"Диагностика новых эффектов недоступна"},503)
                optical=getattr(self.server,"optical",None)
                palette=getattr(self.server,"optical_palette",None)
                room=getattr(self.server,"room_profile",None)
                candidates=self.optical_candidates(optical,sync) if optical is not None else []
                return self.send_json(view.snapshot(sync.state(),
                    room=room.snapshot() if room is not None else {},
                    candidates=candidates,
                    palette=palette.snapshot(candidates) if palette is not None else {}))
            if path == "/__sync/ab-lab":
                if self.command != "POST" or body is None or self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Модель A/B доступна только локальной панели"},403)
                lab=getattr(self.server,"ab_lab",None)
                if lab is None:
                    return self.send_json({"error":"Лаборатория пока недоступна"},503)
                try:
                    data=json.loads(body)
                    if type(data) is not dict:
                        raise ValueError("Неверный запрос A/B")
                    state=enriched_state(self.server)
                    state["ab_room"]=state.get("room_profile")
                    track=data.get("track")
                    state["ab_smoothness"]=sync.track_smoothness.value(track) if isinstance(track,str) else 0
                    return self.send_json(lab.handle(data,state))
                except (ValueError,TypeError) as exc:
                    return self.send_json({"error":str(exc)[:220]},400)
                except RuntimeError as exc:
                    return self.send_json({"error":str(exc)[:220]},409)
            if path == "/__sync/instruments":
                if self.command!="POST" or body is None or self.headers.get("X-Sync")!="1":
                    return self.send_json({"error":"Признаки доступны только для чтения из панели"},403)
                view=getattr(self.server,"instrument_view",None)
                if view is None:
                    return self.send_json({"error":"Диагностика инструментов недоступна"},503)
                try:
                    data=json.loads(body)
                    ctx=enriched_state(self.server)
                    if data=={"op":"catalog"}:
                        return self.send_json({"tracks":view.available()})
                    if type(data) is not dict or set(data)!={"op","track"} or data["op"]!="read":
                        raise ValueError("Неверное действие")
                    track=data["track"]
                    if track is None:
                        track=ctx.get("preset_track")
                    elif not isinstance(track,str) or not track.startswith("C · AI · ") or track not in ctx["choices"]["pilot"]:
                        raise ValueError("Выбери точную карту C")
                    timeline=ctx.get("timeline_context") or {}
                    position=timeline.get("position_s") if timeline.get("track")==track else None
                    return self.send_json(view.read(track,position=position))
                except (ValueError,TypeError) as exc:
                    return self.send_json({"error":str(exc)[:220]},400)
            if path == "/__sync/timeline":
                if self.command != "GET" or body is not None or self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Таймлайн доступен только для чтения из панели"},403)
                view = getattr(self.server,"timeline_view",None)
                if view is None:
                    return self.send_json({"error":"Таймлайн недоступен"},503)
                ctx = enriched_state(self.server).get("timeline_context")
                if ctx is None:
                    return self.send_json(view.read(None))
                return self.send_json(view.read(ctx["track"],position=ctx["position_s"],sensitivity=ctx["sensitivity"]))
            if path == "/__sync/presets":
                if self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Наборы доступны только из панели"},403)
                store = getattr(self.server,"preset_store",None)
                if store is None:
                    return self.send_json({"error":"Хранилище наборов недоступно"},503)
                track = enriched_state(self.server).get("preset_track")
                if self.command == "GET" and body is None:
                    return self.send_json(store.snapshot(track))
                if self.command != "POST" or body is None:
                    return self.send_json({"error":"Неверное действие с набором"},400)
                try:
                    return self.send_json(store.mutate(json.loads(body),track))
                except (ValueError,TypeError,OSError) as exc:
                    return self.send_json({"error":str(exc)[:200]},400)
            if path == "/__sync/preset-apply":
                if self.command != "POST" or body is None or self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Применение только по запросу из панели"},403)
                try:
                    data=json.loads(body)
                    if type(data) is not dict or set(data)!={"settings","brightness","expected_pilot"}:
                        raise ValueError("Неверный запрос применения")
                    clean=validated_preset(data["settings"],data["brightness"])
                    with sync.actions:
                        before=sync.state()
                        if before.get("mode")!="idle":
                            return self.send_json({"error":"Останови музыку перед применением набора"},409)
                        if data["expected_pilot"]!=before["settings"].get("pilot"):
                            return self.send_json({"error":"Карта изменилась, обнови набор"},409)
                        # Settings-only action has no radio or start semantics.
                        sync.command("settings",clean["brightness"],options=clean["settings"])
                    return self.send_json(enriched_state(self.server))
                except (ValueError,TypeError,OSError) as exc:
                    return self.send_json({"error":str(exc)[:200]},400)
            if path == "/__sync/room-profile":
                if self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Карта ленты доступна из локальной панели"},403)
                profile = getattr(self.server, "room_profile", None)
                if profile is None:
                    return self.send_json({"error":"Хранилище карты ленты недоступно"},503)
                if self.command == "GET":
                    return self.send_json(profile.snapshot())
                try:
                    data = json.loads(body)
                    if type(data) is dict and set(data) == {"op","boundaries"} and data["op"] == "save":
                        with sync.actions:
                            result=profile.set(data["boundaries"])
                            self.forget_manual_bulk()
                            self.forget_controller_probe()
                            self.invalidate_optical();self.server.palette_last=None
                        return self.send_json(result)
                    if type(data) is dict and set(data) == {"op"} and data["op"] == "reset":
                        with sync.actions:
                            result=profile.reset()
                            self.forget_manual_bulk()
                            self.forget_controller_probe()
                            self.invalidate_optical();self.server.palette_last=None
                        return self.send_json(result)
                    if type(data) is dict and set(data) == {"op","boundaries"} and data["op"] == "show":
                        return self.show_room_boundaries(sync,profile,data["boundaries"])
                    raise ValueError("Неверная команда карты ленты")
                except (ValueError,TypeError) as exc:
                    return self.send_json({"error":str(exc)[:140]},400)
                except OSError:
                    return self.send_json({"error":"Не удалось записать профиль карты ленты"},500)
            if path == "/__sync/monitors" and body is None:
                return self.send_json(sources.outputs())
            if path == "/__sync/track-smoothness":
                if self.command!="POST" or body is None or self.headers.get("X-Sync")!="1":
                    return self.send_json({"error":"Изменение только из локальной панели"},403)
                if len(body)>1024:
                    return self.send_json({"error":"Запрос слишком длинный"},413)
                try:
                    data=json.loads(body)
                    if type(data) is not dict or set(data)!={"track","value"} or type(data["track"]) is not str:
                        raise ValueError("Неверная настройка трека")
                    if data["track"] not in sync.pilot_choices:
                        raise ValueError("Трек не найден")
                    return self.send_json(sync.track_smoothness.set(data["track"],data["value"]))
                except (ValueError,TypeError,OSError) as exc:
                    return self.send_json({"error":str(exc)[:200]},400)
            if path in ("/api/diy_deferred_probe", "/api/diy_deferred_abort",
                        "/api/diy_deferred_pattern_probe", "/api/native_return_probe", "/api/accent_audition", "/api/accent_short_audition", "/api/music_accent_begin",
                        "/api/music_accent_den", "/api/music_accent_fire", "/api/music_accent_abort_wait", "/api/diy_timed_prepare",
                        "/api/diy_timed_reveal", "/api/diy_timed_abort"):
                # The proxy command has no generic browser-forwarding path.
                return self.send_json({"error":"Используй защищённую ручную пробу из панели."},403)
            if path == "/__sync/controller-probe":
                if self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Проба доступна только из локальной панели."},403)
                if self.command == "GET":
                    return self.controller_probe(sync)
                try:
                    data = json.loads(body)
                    if data is None:
                        raise ValueError("Выбери одну пробу")
                    return self.controller_probe(sync,data)
                except (ValueError,TypeError) as exc:
                    return self.send_json({"error":str(exc)[:200]},400)
            if path == "/__sync/transport-test":
                if self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Замер доступен только из локальной панели"},403)
                if self.command == "GET":
                    return self.test_transport(sync)
                try:
                    data = json.loads(body)
                    if data is None:
                        raise ValueError("Нужна команда тестировщика")
                    return self.test_transport(sync,data)
                except (ValueError,TypeError) as exc:
                    return self.send_json({"error":str(exc)[:200]},400)
            if path == "/__sync/optical-calibration":
                if self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Наблюдения доступны только из локальной панели"},403)
                optical = getattr(self.server,"optical",None)
                if optical is None:
                    return self.send_json({"error":"Хранилище наблюдений недоступно"},503)
                if self.command == "GET":
                    return self.send_json(self.optical_snapshot(optical,sync))
                try:
                    data=json.loads(body)
                    if type(data) is not dict:
                        raise ValueError("Неверное действие")
                    if data.get("op")=="save" and {"op","sample_id","seen","rating"} <= set(data) <= {"op","sample_id","seen","rating","relative","conditions"}:
                        row=optical.save(data["sample_id"],data["seen"],data["rating"],
                            **{k:data[k] for k in ("relative","conditions") if k in data})
                        return self.send_json(self.optical_snapshot(optical,sync) | {"saved":row["id"]})
                    if set(data)=={"op","id"} and data["op"]=="clear":
                        optical.clear(data["id"])
                        return self.send_json(self.optical_snapshot(optical,sync))
                    if data=={"op":"cancel"}:
                        optical.invalidate()
                        self.server.palette_last=None
                        return self.send_json(self.optical_snapshot(optical,sync))
                    palette=getattr(self.server,"optical_palette",None)
                    if palette is not None and data.get("op") in ("approve_pair","enable_palette"):
                        with sync.actions:
                            thread=getattr(sync,"_thread",None)
                            if sync.state()["mode"]!="idle" or (thread is not None and thread.is_alive()):
                                return self.send_json({"error":"Останови музыку перед изменением палитры"},409)
                            candidates=self.optical_candidates(optical,sync)
                            if set(data)=={"op","id","approved"} and data["op"]=="approve_pair":
                                palette.set(data["id"],data["approved"],candidates)
                            elif set(data)=={"op","enabled"} and data["op"]=="enable_palette":
                                palette.set_enabled(data["enabled"])
                            else:
                                raise ValueError("Неверное действие с палитрой")
                        return self.send_json(self.optical_snapshot(optical,sync))
                    raise ValueError("Неизвестное действие с наблюдением")
                except StaleSample as exc:
                    return self.send_json({"error":str(exc)},409)
                except (ValueError,TypeError) as exc:
                    return self.send_json({"error":str(exc)[:140]},400)
                except OSError:
                    return self.send_json({"error":"Не удалось записать оптические наблюдения"},500)
            if path == "/__sync/palette-test":
                if self.command != "POST" or body is None or self.headers.get("X-Sync") != "1":
                    return self.send_json({"error":"Тест запускается только вручную из локальной панели"},403)
                if len(body) > 256:
                    return self.send_json({"error":"Запрос теста слишком длинный"},413)
                try:
                    return self.test_palette(sync,json.loads(body))
                except ValueError as exc:
                    return self.send_json({"error":str(exc)},400)
            if path == "/__sync/action" and body is not None:
                data = json.loads(body)
                if not isinstance(data, dict):
                    raise ValueError("JSON object required")
                if data.get("op") in ("stop","off","disconnect"):
                    bridge=getattr(self.server,"deferred_bridge",None)
                    if bridge is not None:
                        try:
                            bridge.abort()
                        except (OSError,RuntimeError,ValueError):
                            pass  # the normal Stop/Off still waits for the bounded probe cleanup
                with sync.actions:
                    self.invalidate_optical()
                    self.server.palette_last = None
                    self.forget_manual_bulk()
                    self.forget_controller_probe()
                    sync.command(data.get("op"), data.get("brightness", 2), data.get("monitor"),
                                 data.get("settings"))
                return self.send_json(enriched_state(self.server))
            if self.command == "GET":
                if path in ("/", "/index.html"):
                    return self.send(200, "text/html; charset=utf-8", ui_page(preview=not sync.proxy))
                if path == "/tauri-shim.js":
                    if not sync.proxy:
                        return self.send_json({"error":"Native controls are disabled in preview"},404)
                    shim = UI.parents[1] / "glowmote-proxy" / "src" / "tauri-shim.js"
                    return self.send(200,"text/javascript; charset=utf-8",shim.read_bytes())
                if path in STATIC_UI:
                    resource = UI / path[1:]
                    if not resource.is_file():
                        return self.send_json({"error":"UI file not found"},404)
                    if not sync.proxy and path == "/main.js":
                        return self.send_json({"error":"Native controls are disabled in preview"},404)
                    return self.send(200, STATIC_UI[path], resource.read_bytes())
            if not sync.proxy:
                return self.send_json({"error": "Preview only"}, 404)
            # A built-in manual command takes precedence over live sync.
            if body is not None and path not in ("/api/status", "/api/info", "/api/scan_lights"):
                with sync.actions:
                    self.invalidate_optical()
                    self.server.palette_last = None
                    self.forget_manual_bulk()
                    self.forget_controller_probe()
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
    parser.add_argument("--device", default=os.environ.get("RGB_LIGHT_DEVICE"), help="Exact BLE controller name; required for real output")
    args = parser.parse_args()
    if not args.preview and (not args.device or len(args.device)>128 or not args.device.isprintable()):
        parser.error("Set --device NAME or RGB_LIGHT_DEVICE for real output; use --preview to run with no hardware.")
    DATA_HOME.mkdir(parents=True,exist_ok=True,mode=0o700)
    (DATA_HOME/"pilot").mkdir(exist_ok=True,mode=0o700)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    proxy = None if args.preview else Proxy()
    sync = Sync(proxy,device=args.device or "Preview (no hardware)")
    child = None
    with ThreadingHTTPServer(("127.0.0.1", 8815), Handler) as server:
        server.sync = sync
        server.room_profile = inherit_previous_layout()
        sync.room_profile = server.room_profile
        server.optical = inherit_color_test()
        from optical_palette import OpticalPalette
        server.optical_palette=OpticalPalette() if type(proxy) is Proxy else OpticalPalette(None)
        sync.optical_store=server.optical
        sync.optical_palette=server.optical_palette
        server.preset_store = PresetStore(PRESET_PROFILE if type(proxy) is Proxy else None)
        server.timeline_view = TimelineView()
        from effect_preview_0217 import EffectPreview
        server.effect_preview=EffectPreview()
        from instrument_cues_v2 import CueView
        server.instrument_view=CueView()
        sync.instrument_cues=server.instrument_view
        from primary_cues_012 import PrimaryCueView
        sync.primary_cues=PrimaryCueView()
        from envelope_wave_012 import EnvelopeView
        sync.envelope_cues=EnvelopeView()
        from arrangement_013 import ArrangementView
        sync.arrangement_view=ArrangementView()
        from silence_seek_0216 import SilenceView
        sync.silence_view=SilenceView()
        from ab_lab import ABLab
        server.ab_lab = ABLab()
        server.terminal_theme = KittyTheme()
        try:
            if proxy:
                probe_token=secrets.token_hex(32)
                server.deferred_bridge=DeferredBridge(proxy.port,probe_token)
                sync.native_accent_bridge=server.deferred_bridge
                child = subprocess.Popen([os.fspath(args.binary.resolve()), "--listen",
                                          "127.0.0.1:8814", "--scan-secs", "10"],
                                         env=(os.environ | {"GLOWMOTE_DEFERRED_TOKEN":probe_token, "GLOWMOTE_TIMED_DEFERRED_ENABLE":"0"}))
                for _ in range(50):
                    time.sleep(.1)
                    if child.poll() is not None:
                        sys.exit("Glowmote остановился. Проверьте BlueZ и свободен ли порт 8814.")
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
                try:
                    bridge=getattr(server,"deferred_bridge",None)
                    if bridge is not None:
                        try:
                            bridge.abort()
                        except (OSError,RuntimeError,ValueError):
                            pass
                    server.effect_preview.close()
                    server.ab_lab.close()
                finally:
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
