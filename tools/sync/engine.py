"""Serial, rate-limited updates through Glowmote's local HTTP API."""
import http.client
import json
import threading
import time
from collections import deque
from contextlib import closing

import sources
from track_transitions import TrackSmoothness, TransitionShaper, effective_smoothness, PROFILE as SMOOTHNESS_PROFILE
from telemetry import Telemetry, ObservedProxy, slot_reason, PROFILE as TELEMETRY_HOME
from music_engine import Analyzer, DT
from pilot_sync import Pilot
from neural_reactions import trail_pixels
from music_follow import AUTO, Follow, FollowAnchored
from sync_position import anchor_allows
from neural_catalog import choices as neural_choices
from color_zones import propose_zones, entry_fill, tone_zones, quiet_bulk_slot
from original_composition import composition, extra_fill, slot, runs, PATTERN_NAMES, dim_trail, fast_compact, entrance_slot, recovery_slot, hold_same_intensity
from transport_test import recent as recent_bench, load as load_bench
from send_policy import Policy, fill_key, bulk_key, packet_bin, mandatory as mandatory_cue
from weak_percussion import accent_bulk, confirmed_room, usable as weak_usable
from room_composition import compose_room
from catalog_effects import compose_catalog
from optical_palette import apply_calibrated_bulk

def accent_instrument_bulk(*args,**kwargs):
    # Load the optional pure module only when the experimental setting is on.
    from instrument_accents import accent_bulk as apply
    return apply(*args,**kwargs)

from music_visuals import (LEDS, LIMIT, DEFAULTS, CHOICES, Renderer, expand,
                           quantize, settings)

# Default release settings; optional experimental controls remain opt-in.
STARTUP_BRIGHTNESS = 3
STARTUP_SETTINGS = DEFAULTS | {
    "pilot": AUTO, "scheduler_v2": True, "weak_percussion": True,
    "room_effects": True, "catalog_effect": "auto", "color_separation": True,
    "primary_reaction": True, "bass_wave": True, "quiet_fade": True,
    "arrangement_6s": True, "spatial_dwell": True,
    "history_ack_recording": True, # anonymous diagnostic archive, not renderer policy
    "optional_conflict_rank": False, # explicit optional rank only
    "same_wire_creative": False, # same-wire shadow, no new output authority
    "strict_c_priority": False, # explicit tradeoff: original rhythm before optional dwell
}
DEVICE = "ISP-EXAMPLE"
MODES = ("cinema", "music", "classic")
# Separate global peaks by at least two updates (rise + fall).
FRAME_INTERVAL = .18


def native_gradient(proxy,brightness,speed,variant=0):
    # Same palette as light check 4C. The scene endpoint scales RGB internally.
    palette=["ff0000","960064","640096","0000ff","640096","960064"] if brightness>=2 else [
        "ff0000","800080","0000ff","800080"]
    if variant==12:
        # Emerald to mint and back. Each stop has one RGB budget.
        palette=[bytes((0,255-b,b)).hex() for b in (0,45,95,145,100,50)]
    elif variant==13:
        # White to amber without simultaneous red and green zones.
        palette=["555555","803f40","aa3520","cc3300","aa3520","803f40"]
    elif variant==10:
        palette=[bytes((r,0,255-r)).hex() for r in (130,170,210,185,150,100)]
    elif variant==11:
        palette=["0032cd","009669","00649b","0000ff","960069","64009b"]
    elif variant in (8,9):
        # Indigo → violet → orchid. All stops stay within one RGB budget.
        stops=(0,50,100,150,100,50) if variant==8 else (50,100,150,200,150,100)
        palette=[bytes((red,0,255-red)).hex() for red in stops]
    elif variant in (4,5,6,7):
        # Cool intro palette. Channel sums stay within the original scene budget.
        green=(100,150,200,150)[variant-4]
        palette=[bytes((0,g,255-g)).hex() for g in (0,50,green,50,0)]+["64009b"]
    elif variant:
        # Small hue steps around the original palette, conserving each RGB sum.
        shift=(0,1,2,1)[variant]
        budget=255*brightness//100
        levels=[budget,budget*3//5,budget*2//5,0,budget*2//5,budget*3//5]
        levels=[max(0,k-min(shift,budget-1)) for k in levels]
        palette=[bytes((min(255,(100*v+brightness-1)//brightness),0,
                        min(255,(100*(budget-v)+brightness-1)//brightness))).hex() for v in levels]
    proxy.api("scene_effect",effect=9,colors=palette,speed=speed,brightness=brightness,reverse=False)


def uniform_native_fade_input(zones,features):
    return (features.get("direct_fill") is True and len(zones)==12 and len(set(zones))==1
            and zones[0]!="#000000")


def accent_pixels(color,features):
    if 'ai_fifth' in features:
        return ['#000000' if i*5//LEDS==features['ai_fifth'] else color for i in range(LEDS)]
    return ['#000000' if i%3==features['ai_omit'] else color for i in range(LEDS)]


def pair_pixels(color,phase):
    return [color if (i//2)%2==phase else "#000000" for i in range(LEDS)]


def spaced_pixels(zones,stride,white_gap=0,brightness=2):
    """Keep physical indices fixed even at zone boundaries."""
    # A neutral white needs one step on each channel. Never exceed the cap.
    gap = white_gap if stride==3 and brightness>=2 and white_gap in (1,2) else -1
    return [rgb if i%stride==0 else "#010101" if i%stride==gap else "#000000"
            for i,rgb in enumerate(expand(zones))]


class Proxy:
    def __init__(self, port=8814):
        self.port = port
        self.transport_identity=None
        self._transport_local=threading.local()

    def request(self, method, path, body=None, timeout=8):
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)) as conn:
            headers = {"Content-Type": "application/json"} if body is not None else {}
            conn.request(method, path, body, headers)
            res = conn.getresponse()
            return res.status, res.getheader("Content-Type", "application/octet-stream"), res.read()

    def api(self, endpoint, **params):
        self._transport_local.receipt=None
        status, _, raw = self.request("POST", "/api/" + endpoint, json.dumps(params),
                                      timeout=20 if endpoint in ("scan_lights", "connect") else 5)
        data = json.loads(raw)
        if status != 200 or not isinstance(data, dict) or "ok" not in data:
            message = data.get("error") if isinstance(data, dict) else None
            raise RuntimeError(message or f"Glowmote: HTTP {status}")
        if endpoint=="status":
            from passive_timing_0214 import identity
            ident=data.get("transport_identity")
            self.transport_identity=ident if identity(ident) else None
        if endpoint in ("diy_fill","diy_upload"):
            from passive_timing_0214 import valid_receipt
            r=data.get("transport_receipt")
            if valid_receipt(r,self.transport_identity):self._transport_local.receipt=r
        return data["ok"]

    def transport_receipt(self):
        return getattr(self._transport_local,"receipt",None)

    def confirmed_transport_result(self, endpoint, result):
        # Only called after this adapter validated HTTP 200 and decoded an
        # explicit JSON "ok". Rust unit success is null for upload/scene;
        # a fill or solid colour is a real nonempty command acknowledgement.
        if endpoint in ("diy_upload", "scene_effect"):
            return result is None
        if endpoint in ("diy_fill", "color"):
            return type(result) is str and bool(result.strip())
        return False


def mix(previous, rgb, factor):
    return tuple(round(old + (new - old) * factor) for old, new in zip(previous, rgb))


def for_glowmote(rgb, brightness):
    # Glowmote applies a minimum of 2 to every nonzero component. At low
    # brightness, leaving faint channels enabled would turn most scenes grey.
    threshold = 100 / brightness
    return tuple(v if v >= threshold else 0 for v in rgb)


def hexcolor(rgb):
    return bytes(rgb).hex()


def music_pixels(bands, brightness, leds=LEDS):
    if len(bands) != 3 or type(brightness) is not int or not 1 <= brightness <= LIMIT:
        raise ValueError("Неверные значения музыкального режима")
    # A separate primary color per third of the garland. Scale the channel
    # directly because the captured DIY bulk frame stores RGB without a
    # separate brightness field.
    peak = (1 << 8) - 1
    ceiling = peak * brightness // 100
    result = []
    for index in range(leds):
        zone = min(2, index * 3 // leds)
        level = max(0, min(ceiling, round(ceiling * max(0.08, bands[zone]))))
        rgb = (level, 0, 0) if zone == 0 else ((0, level, 0) if zone == 1 else (0, 0, level))
        result.append("#" + hexcolor(rgb))
    return result


class Sync:
    def __init__(self, proxy, device=DEVICE):
        self.proxy = proxy  # None means preview: no Bluetooth operations
        self.device = device
        self.telemetry = Telemetry(path=TELEMETRY_HOME if type(proxy) is Proxy else None)
        self.track_smoothness = TrackSmoothness(SMOOTHNESS_PROFILE if type(proxy) is Proxy else None)
        self.actions = threading.RLock()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.pilot_choices, pilot_labels = neural_choices()
        self._state = dict(mode="idle", brightness=STARTUP_BRIGHTNESS, color="000000", message="",
                           device=device, preview=proxy is None, limit=LIMIT,
                           settings=dict(STARTUP_SETTINGS),
                           choices=CHOICES | {"pilot": self.pilot_choices}, pilot_labels=pilot_labels,
                           zones=[], composition_zones=[], composition_pattern="", features={})
        if type(proxy) is Proxy:
            from history_pref_0219 import load as load_history_pref
            self._state["settings"]["history_ack_recording"]=load_history_pref()
            from creative_pref_0223 import load as load_creative_pref
            self._state["settings"].update(load_creative_pref())
        self._transport_bench = load_bench(device) if isinstance(proxy,Proxy) else {}
        self._passive_timing_fault=False
        self._next = False
        self._last_seen = time.monotonic()

    def update(self, **fields):
        with self._lock:
            self._state.update(fields)

    def state(self):
        with self._lock:
            self._last_seen = time.monotonic()
            state = dict(self._state)
        state['telemetry'] = self.telemetry.snapshot()
        state['track_smoothness'] = self.track_smoothness.snapshot()
        return state

    def stop(self):
        with self.actions:
            self._stop.set()
            if self._thread:
                self._thread.join(timeout=7)
                if self._thread.is_alive():
                    raise RuntimeError("Ожидаю завершения предыдущей команды")
                self._thread = None
            self._next = False
            self.update(mode="idle", zones=[], composition_zones=[], composition_pattern="", features={},
                        primary_reaction_last=None,envelope_reaction_last=None,arrangement_reaction_last=None,spatial_dwell_last=None,
                        latency=None,message="Синхронизация остановлена")

    def ensure_device(self):
        if self.proxy is None:
            return
        current = self.proxy.api("status")
        if current is None:
            names = self.proxy.api("scan_lights")
            if names.count(self.device) != 1:
                raise RuntimeError(f"Нужна одна {self.device}. Поднесите адаптер ближе и повторите.")
            self.proxy.api("connect", name=self.device)
            current = self.proxy.api("status")
        if current != self.device:
            raise RuntimeError(f"Ожидается {self.device}, выбрано {current}. Проверьте подключение.")

    def command(self, op, brightness=2, monitor=None, options=None):
        if type(brightness) is not int or not 1 <= brightness <= LIMIT:
            raise ValueError("Неверная яркость")
        if op not in (*MODES, "red", "green", "off", "stop", "brightness", "connect", "settings", "next"):
            raise ValueError("Неизвестная команда")
        with self.actions:
            if op in ("settings", "next", "music", "brightness"):
                with self._lock:
                    if op == "next" and self._state["mode"] != "music":
                        raise ValueError("Включите музыку")
                    if options is not None:
                        previous=self._state["settings"]
                        proposed=settings(options,previous,pilot_choices=self.pilot_choices)
                        if (self._state["mode"]=="music" and
                                any(proposed.get(k)!=previous.get(k) for k in ("weak_percussion","room_effects","catalog_effect","scheduler_v2","instrument_reaction","primary_reaction","bass_wave","quiet_fade","calm_smooth","arrangement_6s","spatial_dwell","sync_lock_v2","persistent_ack_timing","history_ack_recording","optional_conflict_rank","same_wire_creative","strict_c_priority"))):
                            raise ValueError("Остановите музыку, чтобы изменить дополнительные эффекты или планировщик")
                        if (self._state["mode"]!="idle" and any(proposed.get(k)!=previous.get(k) for k in ("optional_conflict_rank","same_wire_creative","strict_c_priority"))):
                            raise ValueError("Остановите синхронизацию, чтобы изменить приоритет слоёв")
                        if (self._state["mode"]!="idle" and proposed.get("history_ack_recording")!=previous.get("history_ack_recording")):
                            raise ValueError("Остановите синхронизацию, чтобы изменить запись архива")
                        if (type(self.proxy) is Proxy and
                                proposed.get("history_ack_recording")!=previous.get("history_ack_recording")):
                            from history_pref_0219 import save as save_history_pref
                            try:save_history_pref(proposed["history_ack_recording"])
                            except OSError as exc:
                                # Refusal to record takes effect even if durable opt-out
                                # cannot be written. Do not silently claim persistence.
                                if proposed["history_ack_recording"] is False:
                                    self._state["settings"]=previous|{"history_ack_recording":False}
                                    raise ValueError("Архив выключен до следующего запуска; сохранить настройку не удалось") from exc
                                raise ValueError("Не удалось сохранить настройку архива") from exc
                        if type(self.proxy) is Proxy:
                            from creative_pref_0223 import KEYS as creative_keys,save as save_creative_pref
                            if any(proposed.get(k)!=previous.get(k) for k in creative_keys):
                                try:save_creative_pref(proposed)
                                except OSError as exc:raise ValueError("Не удалось сохранить новые рисунки; настройка не применена") from exc
                        self._state["settings"] = proposed
                    self._state["brightness"] = brightness
                    if op == "next":
                        self._next = True
                if op != "music":
                    return
            if op == "music" and len(self.pilot_choices) == 1:
                raise RuntimeError("Локальных карт C нет. Свет не изменён.")
            if op == "cinema" and monitor not in sources.outputs():
                raise ValueError("Выберите доступный монитор Hyprland")
            self.stop()
            if op == "stop":
                return
            self.update(brightness=brightness, message="Проверка подключения…")
            try:
                self.ensure_device()
            except Exception:
                self.update(message="Не удалось подключиться")
                raise
            if op == "connect":
                self.update(message="Предпросмотр" if self.proxy is None else "Подключено")
                return
            if op == "off":
                if self.proxy:
                    self.proxy.api("power", on=False)
                self.update(color="000000", message="Выключено")
                return
            if self.proxy:
                # Setting power can restore the previous hardware state briefly.
                self.proxy.api("power", on=True)
            if op in ("red", "green"):
                color = "ff0000" if op == "red" else "00ff00"
                if self.proxy:
                    self.proxy.api("color", rgb=color, brightness=brightness)
                self.update(color=color, message="Тест цвета")
                return
            self._stop = threading.Event()
            self.state()
            self.update(mode=op, message="Синхронизация активна")
            self._thread = threading.Thread(target=self.run, args=(op, monitor, self._stop),
                                            daemon=True)
            self._thread.start()

    def run(self, mode, monitor, stop):
        previous = (0, 0, 0)
        sent = None
        next_send = 0
        try:
            if mode == "music":
                self.run_music(stop)
                return
            stream = sources.screen(stop, monitor) if mode == "cinema" else sources.music(stop)
            with closing(stream):
                for rgb in stream:
                    with self._lock:
                        brightness = self._state["brightness"]
                        expired = time.monotonic() - self._last_seen > 12
                    if stop.is_set():
                        break
                    if expired:
                        self.update(message="Панель закрыта или не отвечает, захват остановлен")
                        break
                    if mode == "classic":
                        bands = rgb
                        colors = music_pixels(bands, brightness)
                        color = tuple(round(v * 255) for v in bands)
                    else:
                        previous = mix(previous, rgb, .42)
                        color = for_glowmote(previous, brightness)
                        colors = None
                    if time.monotonic() < next_send:
                        continue
                    if sent and sent[1] == brightness and max(abs(a-b) for a, b in zip(color, sent[0])) < 8:
                        continue
                    if self.proxy:
                        if self.proxy.api("status") != self.device:
                            raise RuntimeError("Потеряно соединение с гирляндой")
                        if stop.is_set():
                            break
                        if mode == "classic":
                            if sent is None:
                                self.proxy.api("diy", on=True, keep=True)
                            self.proxy.api("diy_upload", pixels=colors)
                        else:
                            self.proxy.api("color", rgb=hexcolor(color), brightness=brightness)
                    sent = (color, brightness)
                    next_send = time.monotonic() + (.22 if mode == "classic" else .18)
                    shown = colors[LEDS // 6] if mode == "classic" else hexcolor(color)
                    self.update(color=shown.lstrip("#"),
                                zones=[colors[i] for i in (0, LEDS//2, LEDS-1)] if colors else [])
        except Exception as exc:
            self.update(message="Захват остановлен: " + str(exc)[:200])
        finally:
            self.update(mode="idle")

    def run_music(self, stop):
        self.telemetry.start()
        if type(self.proxy) is Proxy and self._state["settings"].get("persistent_ack_timing") is True and not self._passive_timing_fault:
            try:
                from passive_timing_0214 import PassiveTiming,identity
                device=self.proxy.transport_identity
                if identity(device):self.telemetry.passive_timing=PassiveTiming(device)
                else:self.telemetry.last_passive=dict(recording=False,error=False,reason="bound_device_unavailable")
            except (OSError,RuntimeError,TypeError,ValueError):
                self.telemetry.last_passive=dict(recording=False,error=True,reason="passive_store_unavailable")
        if type(self.proxy) is Proxy and self._state["settings"].get("history_ack_recording") is True:
            try:
                from historical_ack_0219 import HistoricalAckTiming,identity
                device=self.proxy.transport_identity
                if identity(device):self.telemetry.historical_ack_timing=HistoricalAckTiming(device)
                else:self.telemetry.last_historical_ack_timing=dict(recording=False,error=False,reason="bound_device_unavailable",authority=False)
            except (OSError,RuntimeError,TypeError,ValueError,RecursionError):
                self.telemetry.last_historical_ack_timing=dict(recording=False,error=True,reason="history_unavailable",authority=False)
        try:
            return self._run_c_music(stop)
        except Exception as exc:
            self.telemetry.event("session_error",detail=type(exc).__name__)
            raise
        finally:
            self.telemetry.stop()
            if (self.telemetry.last_passive or {}).get("error"):self._passive_timing_fault=True

    def _run_c_music(self, stop):
        meter=self.telemetry
        # Session-scoped opt-in: an in-progress transmitter never changes policy mid-command.
        with self._lock:
            policy=Policy() if self._state["settings"].get("scheduler_v2") is True else None
            weak_enabled=self._state["settings"].get("weak_percussion") is True
            room_enabled=self._state["settings"].get("room_effects") is True
            catalog_mode=self._state["settings"].get("catalog_effect","off")
            pitch_enabled=bool(policy and self._state["settings"].get("instrument_reaction") is True)
            primary_requested=self._state["settings"].get("primary_reaction") is True
            primary_enabled=bool(policy and primary_requested)
            bass_wave=bool(policy and self._state["settings"].get("bass_wave") is True)
            quiet_fade=bool(policy and self._state["settings"].get("quiet_fade") is True)
            calm_smooth=bool(policy and self._state["settings"].get("calm_smooth") is True)
            arrangement_enabled=bool(policy and self._state["settings"].get("arrangement_6s") is True)
            spatial_enabled=bool(policy and self._state["settings"].get("spatial_dwell") is True)
            anchored_sync=self._state["settings"].get("sync_lock_v2") is True
            native_beta=self._state["settings"].get("native_accent_beta") is True
            native_settings=dict(self._state["settings"]);native_brightness=self._state["brightness"]
            same_wire_enabled=bool(policy and self._state["settings"].get("same_wire_creative") is True)
        same_wire_runtime=None
        if same_wire_enabled:
            try:
                from same_wire_runtime_0220 import Runtime as CreativeRuntime, recheck_multicolor
                from lease_origin_width_0222 import recheck_width
                from same_wire_gate_0220 import FrameIdentity as CreativeIdentity
                from inplace_draft_0217 import digest as creative_digest, expand as creative_expand
                same_wire_runtime=CreativeRuntime(meter)
                meter.same_wire_tracker=same_wire_runtime
            except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError,ImportError):
                same_wire_runtime=None
        room=getattr(self,"room_profile",None) if weak_enabled or room_enabled or pitch_enabled or primary_enabled or bass_wave or arrangement_enabled else None
        room_snapshot=room.snapshot() if room is not None else None
        native_session=None
        native_observations=deque(maxlen=128)
        if native_beta:
            self.update(native_accent_status="β: нужен проверенный короткий тест, совпадение карты/настроек и C-привязка V2.")
            if policy and anchored_sync and type(self.proxy) is Proxy:
                try:
                    from native_music_runtime_0212 import NativeSession,preparation_status
                    native_details={}
                    native_session=NativeSession.prepare(getattr(self,"native_accent_bridge",None),native_settings,
                        native_brightness,room_snapshot,self.track_smoothness,self.device,diagnostics=native_details)
                    blocked=preparation_status(native_details)
                    if blocked:self.update(native_accent_status=blocked);meter.event("native_music_plan_blocked",**native_details)
                except (OSError,ValueError,TypeError,KeyError,RuntimeError):
                    native_session=None
                if native_session:
                    self.update(native_accent_status="β: локальный план подтверждён; только совпадающие редкие окна.")
        weak_room=confirmed_room(room_snapshot) if room_snapshot is not None and weak_enabled else None
        room_bounds=tuple(room_snapshot["boundaries"])+(room_snapshot["led_count"],) if (
            room_enabled and room_snapshot and not room_snapshot.get("approximate",True) and not room_snapshot.get("warning")) else None
        # Calibration is separately opt-in and applies only to an already
        # approved optional composition. Snapshot one session; a failed or
        # mismatched evidence store must not affect the original path.
        calibration_pairs=()
        store=getattr(self,"optical_store",None)
        palette=getattr(self,"optical_palette",None)
        geometry=getattr(self,"room_profile",None)
        if store is not None and palette is not None and geometry is not None and (room_enabled or catalog_mode!="off"):
            try:
                geo=geometry.snapshot()
                if not geo.get("approximate",True) and not geo.get("warning"):
                    calibration_pairs=tuple(pair for pair in palette.active(store.pair_candidates(self.device))
                        if pair.get("led_count")==geo.get("led_count") and list(pair.get("boundaries",()))==list(geo.get("boundaries",())))
            except (OSError,ValueError,TypeError,KeyError):
                calibration_pairs=()
        # Load the bounded, validated sidecars once, before capture. No audio
        # decoding, disk I/O, ML inference or catalogue scans per frame.
        pitch_plans={}
        pitch_statuses={}
        pitch_room=None
        if pitch_enabled or primary_enabled or bass_wave or arrangement_enabled:
            boundaries=confirmed_room(room_snapshot) if room_snapshot is not None else None
            if boundaries is not None:
                pitch_room=tuple(boundaries)+(LEDS,)
        if pitch_enabled:
            view=getattr(self,"instrument_cues",None)
            if view is not None:
                try:
                    from instrument_lab import locate
                    from neural_map import PREFIX
                    for track_name in view.available()[:32]:
                        if stop.is_set():break
                        try:
                            song=locate(track_name.removeprefix(PREFIX))
                            if hasattr(view,"ready_plan"):
                                reason,plan=view.ready_plan(track_name,uid=song.uid)
                            else:
                                plan=view.prepare(track_name,uid=song.uid)
                                reason="ready" if plan else "missing"
                            pitch_statuses[(track_name,song.uid)]=reason
                            if plan is not None and getattr(plan,"events",()):
                                pitch_plans[(track_name,song.uid)]=plan
                        except (OSError,ValueError,TypeError,KeyError,AttributeError):
                            continue
                except (OSError,ValueError,TypeError,AttributeError):
                    pitch_plans={}
        primary_loader=None
        if primary_enabled and pitch_room is not None:
            try:
                view=getattr(self,"primary_cues",None)
                if view is not None:primary_loader=view.loader()
            except (OSError,RuntimeError,ValueError,TypeError,AttributeError):
                primary_loader=None
        envelope_loader=None
        if quiet_fade or calm_smooth or (bass_wave and pitch_room is not None):
            from envelope_wave_012 import eligible_quiet, fade_color, bass_patch, hold_hue
            try:
                env=getattr(self,"envelope_cues",None)
                if env is not None:envelope_loader=env.loader()
            except (OSError,RuntimeError,ValueError,TypeError,AttributeError):
                envelope_loader=None
        arrangement_loader=None
        if arrangement_enabled and pitch_room is not None:
            from arrangement_013 import accent_existing
            try:
                view=getattr(self,"arrangement_view",None)
                if view is not None:arrangement_loader=view.loader()
            except (OSError,RuntimeError,ValueError,TypeError,AttributeError):
                arrangement_loader=None
        silence_loader=None
        if anchored_sync:
            from silence_seek_0216 import runtime_decision
            try:
                view=getattr(self,"silence_view",None)
                if view is not None:silence_loader=view.loader()
            except (OSError,RuntimeError,ValueError,TypeError,AttributeError):
                silence_loader=None
        from sent_ledger_0217 import EpochSentLedger
        arrangement_sent=EpochSentLedger()
        optional_rank=self._state["settings"].get("optional_conflict_rank") is True
        last_arrangement_ack=None
        # Stage 0.2.6: timing windows are diagnostic only. Even a warm,
        # eligible window never changes an endpoint, waits, or emits a packet.
        strict_worker=None;strict_guard=None
        if spatial_enabled and self._state["settings"].get("strict_c_priority") is True:
            from c_cadence_0220 import StrictBarrierWorker,StrictLeaseGuard
            from early_spatial_026 import freeze as freeze_strict
            strict_worker=StrictBarrierWorker();strict_guard=StrictLeaseGuard()
        plan_worker=None
        if spatial_enabled and getattr(self,"inspect_early_slots",type(self.proxy) is Proxy):
            from early_spatial_026 import PlanWorker, freeze as freeze_spatial, witness as spatial_witness
            plan_worker=PlanWorker()
        meter.event("primary_session",requested=primary_requested,effective=primary_enabled,
                    scheduler_v2=bool(policy),room_ready=pitch_room is not None if primary_enabled else None,
                    loader_ready=primary_loader is not None,old_pitch=pitch_enabled,weak=weak_enabled,
                    room=room_enabled,catalog=catalog_mode,
                    creative_requested=native_settings.get("same_wire_creative") is True,creative_effective=same_wire_runtime is not None,
                    optional_rank=native_settings.get("optional_conflict_rank") is True,strict_c=native_settings.get("strict_c_priority") is True,
                    brightness=native_brightness)
        pitch_sent=set()
        primary_sent=EpochSentLedger()
        bass_sent=EpochSentLedger()
        last_bass_ack=None
        last_primary_ack=None
        weak_track=None
        weak_sent=set()
        # Keep analysing while the BLE transaction waits for its acknowledgments.
        # One replaceable frame only, so a slow adapter never builds a backlog.
        latest = deque(maxlen=1)
        errors = []
        ready = threading.Event()
        transport = sparse_transport = 0.
        # Atomic reference publishes the current MPRIS reader to sender.
        # The sender can invalidate queued frames even before the next PCM hop.
        follow_slot=[None]
        # Audio lock validity is independent of the MPRIS epoch and of V2
        # radio scheduling (the latter may be turned off by the owner).
        sync_slot={"key":None,"valid":False,"generation":0}

        def produce():
            analyzer, renderer = Analyzer(), Renderer()
            manual_pilot = Pilot()
            follow = None
            active_key = None
            last_sync_state = None
            delay = deque(maxlen=16)
            graph = deque(maxlen=100)
            plan_key=None
            plan_published=None
            strict_key=None
            last_requested=None
            ledger_source=None;ledger_generation=0;ledger_pos=None;ledger_at=None;ledger_anchor_epoch=None
            try:
                with closing(sources.live_audio(stop)) as stream:
                    for block in stream:
                        if stop.is_set():
                            break
                        start = time.monotonic()
                        with self._lock:
                            cfg = self._state["settings"]
                            creative_settings_sha=creative_digest(cfg) if same_wire_runtime is not None else None
                            if cfg.get("weak_percussion") is not weak_enabled or cfg.get("catalog_effect","off")!=catalog_mode:
                                cfg=cfg|{"weak_percussion":weak_enabled,"catalog_effect":catalog_mode}
                            if policy or anchored_sync: generation_brightness=self._state["brightness"]
                            manual, self._next = self._next, False
                            expired = start - self._last_seen > 12
                        if expired:
                            raise RuntimeError("Панель закрыта или не отвечает")
                        f = analyzer.process(block, .4 + .012 * cfg["sensitivity"])
                        requested = cfg["pilot"]
                        if last_requested is not None and requested!=last_requested:
                            for loader in (primary_loader,envelope_loader,arrangement_loader,silence_loader,same_wire_runtime):
                                if loader is not None and hasattr(loader,"invalidate"):loader.invalidate()
                            ledger_source=None;ledger_pos=ledger_at=ledger_anchor_epoch=None
                        last_requested=requested
                        pilot = manual_pilot
                        anchor=None
                        anchor_now=start
                        status = "Сверяю позицию карты C · новые команды не отправляются"
                        if requested == AUTO:
                            if follow is None:
                                follow=FollowAnchored() if anchored_sync else Follow()
                                if anchored_sync:follow_slot[0]=follow
                            if anchored_sync:
                                pilot,status,anchor=follow.view
                                anchor_now=time.monotonic()
                                if anchor is not None and not anchor.usable(anchor_now):
                                    pilot=None
                            else:
                                pilot,status=follow.result
                            if pilot is not None:
                                cfg = cfg | {"pilot": pilot.name}
                        elif follow is not None:
                            follow.stop.set()
                            follow=None;follow_slot[0]=None
                        current_key = (requested,id(pilot),cfg["pilot"]) if pilot is not None else None
                        if anchored_sync and requested==AUTO:
                            current_key=(current_key,anchor.epoch if anchor is not None else None)
                        if policy:
                            with self._lock:
                                policy.epoch.source(current_key)
                        if current_key != active_key:
                            meter.event("map_changed", {"track":cfg["pilot"]}, delay_items=len(delay),queued=len(latest))
                            delay.clear()
                            with self._lock:
                                latest.clear()
                            active_key = current_key
                        if pilot is not None and cfg["pilot"] in self.pilot_choices and cfg["pilot"] != AUTO:
                            if pilot.name != cfg["pilot"]:
                                pilot.select(cfg["pilot"])
                            if getattr(pilot,"neural",None) and pilot.tracker:
                                if anchored_sync and requested==AUTO and anchor is not None:
                                    pilot.apply(block,f,cfg,transport,sparse_transport,anchor=anchor,anchor_now=anchor_now)
                                else:
                                    pilot.apply(block, f, cfg, transport, sparse_transport)
                                status = f.get("pilot_status","Сверяю позицию карты C · новые команды не отправляются") if anchored_sync else "Сверяю позицию карты C · новые команды не отправляются"
                            else:
                                status = "Карта C недоступна · новые команды не отправляются"
                        if anchored_sync and requested==AUTO:
                            if "sync_lock" not in f:
                                expected=anchor.expected(anchor_now) if anchor is not None else None
                                state="end" if expected is not None and expected>=anchor.duration else "hold"
                                f["sync_lock"]={"state":state,"reason":((anchor.state.lower() if anchor.state!="Playing" else "waiting-map" if expected is not None else "stale-anchor") if anchor else "missing-anchor"),
                                                "mpris_position":round(expected,3) if expected is not None else None,
                                                "raw_position":None,"anchor_epoch":anchor.epoch if anchor else None,
                                                "anchor_age_ms":round(max(0,anchor_now-anchor.stamp)*1000,1) if anchor else None}
                            diag=f["sync_lock"]
                            sig=(diag.get("state"),diag.get("reason"),diag.get("anchor_epoch"))
                            if sig!=last_sync_state:
                                meter.event("sync_lock",{"track":cfg["pilot"],"position_s":f.get("position")},sync=diag)
                                last_sync_state=sig
                        if anchored_sync:
                            active=bool(requested==AUTO and anchor is not None and f.get("mapped") is True)
                            with self._lock:
                                if current_key!=sync_slot["key"] or active!=sync_slot["valid"]:
                                    sync_slot["generation"]+=1
                                sync_slot["key"]=current_key;sync_slot["valid"]=active
                                sync_generation=sync_slot["generation"]
                        if policy:
                            with self._lock:
                                previous_epoch=policy.epoch.token
                                token=policy.epoch.observe(f.get("mapped"),f.get("position"),start)
                                if previous_epoch!=token:
                                    latest.clear()
                                    delay.clear()
                        # Identity-bound ACK dedup ledger. Temporary unmapped
                        # hops do not clear prior ACKs. A confirmed source
                        # replacement or actual playhead discontinuity does.
                        pdata=getattr(pilot,"data",None)
                        map_uid=pdata.get("id") if isinstance(pdata,dict) and getattr(pilot,"name",None)==cfg["pilot"] else None
                        map_uid=map_uid if type(map_uid) is str else None
                        source=(cfg["pilot"],map_uid) if map_uid else None
                        if source is not None and source!=ledger_source:
                            if ledger_source is not None:
                                for loader in (primary_loader,envelope_loader,arrangement_loader,silence_loader,same_wire_runtime):
                                    if loader is not None and hasattr(loader,"invalidate"):loader.invalidate()
                            ledger_source=source;ledger_generation+=1;ledger_pos=ledger_at=None
                        if source is not None and anchor is not None and anchor.uid==map_uid:
                            if ledger_anchor_epoch is not None and ledger_anchor_epoch!=anchor.epoch and anchor.reason=="seek":
                                ledger_generation+=1;ledger_pos=ledger_at=None
                            ledger_anchor_epoch=anchor.epoch
                        if f.get("mapped") and source is not None:
                            pos=f.get("position")
                            if type(pos) in (int,float):
                                if ledger_pos is not None and (pos<ledger_pos-.24 or pos-ledger_pos>max(0.,start-ledger_at)+.48):
                                    ledger_generation+=1
                                ledger_pos=pos;ledger_at=start
                        if silence_loader is not None:
                            pdata=getattr(pilot,"data",None)
                            silence_uid=pdata.get("id") if isinstance(pdata,dict) else None
                            silence_status,silence_plan=silence_loader.observe(cfg["pilot"],silence_uid)
                            silence_result=runtime_decision(cfg["pilot"],silence_uid,silence_plan,anchor,
                                getattr(pilot,"anchor_matcher",None),block,f,anchor_now)
                            if silence_result is not None:
                                f["mapped_silence"]={"state":silence_result.state,"reason":silence_result.reason}
                                f["_silence_veto_optional"]=True
                        if not f.get("mapped"):
                            if primary_loader is not None:primary_loader.observe(None,None)
                            if envelope_loader is not None:envelope_loader.observe(None,None)
                            if arrangement_loader is not None:arrangement_loader.observe(None,None)
                            meter.event("skip",{"track":cfg["pilot"],"position_s":None},reason="unmapped",
                                        queued=len(latest),delay_items=len(delay))
                            delay.clear()
                            with self._lock:
                                latest.clear()
                                self._state["features"] = {"pilot_status":status} | ({"sync_lock":f["sync_lock"]} if anchored_sync and "sync_lock" in f else {}) | ({"mapped_silence":f["mapped_silence"]} if "mapped_silence" in f else {})
                                self._state["composition_zones"] = []
                                self._state["composition_pattern"] = ""
                            continue
                        self.track_smoothness.select(cfg["pilot"])
                        if strict_worker is not None:
                            live_strict_key=(map_uid,cfg["sensitivity"],cfg["mode"],cfg["blink"],cfg["diversity"],cfg["color_separation"])
                            if strict_key!=live_strict_key:
                                strict_key=live_strict_key
                                strict_worker.submit(strict_key,freeze_strict(pilot,cfg))
                            f["_strict_c_barrier_key"]=strict_key
                            f["strict_c_priority_status"]=strict_worker.status(strict_key)
                        if plan_worker is not None:
                            live_key=(id(pilot),id(getattr(pilot,"neural",None)),id(getattr(pilot,"data",None)),
                                      cfg["sensitivity"],cfg["mode"],cfg["blink"],cfg["diversity"],cfg["color_separation"])
                            if plan_key!=live_key:
                                plan_published=None
                                plan_key=live_key
                                plan_worker.submit(plan_key,freeze_spatial(pilot,cfg))
                            schedule=plan_worker.current(plan_key)
                            if schedule is not None:
                                if plan_published is not schedule:
                                    plan_published=schedule
                                    meter.event("spatial_early_plan",{"track":cfg["pilot"],"map_epoch":token},state="shadow",
                                        windows=len(schedule.windows),source="existing C timeline; current intent still required")
                                advance=f.get("advance")
                                position=f.get("position")
                                pdata=getattr(pilot,"data",None)
                                if type(advance) is int and type(position) in (float,int) and isinstance(pdata,dict):
                                    window=schedule.at(round(position*100)+round(advance/10),pdata.get("id"),cfg["sensitivity"])
                                    if window is not None:f["_spatial_early_window"]=window
                        if pitch_enabled or primary_enabled or envelope_loader is not None or arrangement_loader is not None:
                            pdata=getattr(pilot,"data",None)
                            uid=pdata.get("id") if isinstance(pdata,dict) else None
                        if pitch_enabled:
                            if (cfg["pilot"],uid) in pitch_plans:
                                f["instrument_reaction_uid"]=uid
                                cue=pitch_plans[(cfg["pilot"],uid)].at(f.get("position"))
                                f["instrument_reaction_status"]=(
                                    "Инструментальный кандидат: жду разрешённый пространственный кадр." if cue is not None else
                                    "Высота вокала: локальные данные есть, сейчас нет подтверждённого кандидата.")
                                if pitch_room is None:
                                    f["instrument_reaction_status"]="Высота вокала: нужны сохранённые реальные границы комнаты."
                            else:
                                reason=pitch_statuses.get((cfg["pilot"],uid),"missing")
                                f["instrument_reaction_status"]={
                                    "stale":"Высота вокала: дополнительный файл устарел.",
                                    "invalid":"Высота вокала: дополнительный файл не прошёл проверку.",
                                    "cached-only":"Высота вокала: только существующие признаки C (без реакции).",
                                    "no-supported-cues":"Высота вокала: недостаточно надёжных кандидатов."
                                }.get(reason,"Высота вокала: для этой карты нет проверенного расширенного анализа.")
                        if primary_enabled:
                            if primary_loader is None:
                                f["_primary_trace_state"]="no_room" if pitch_room is None else "no_loader"
                                f["primary_reaction_status"]=("6s: нужны сохранённые границы комнаты."
                                    if pitch_room is None else "6s: загрузчик недоступен, прежний свет сохранён.")
                            elif type(uid) is str:
                                reason,plan=primary_loader.observe(cfg["pilot"],uid)
                                f["_primary_trace_state"]=reason
                                f["primary_reaction_uid"]=uid
                                cue=plan.at(f.get("position")) if plan is not None else None
                                if cue is not None:
                                    f["primary_reaction_candidate"]=cue.public()
                                f["primary_reaction_status"]=(
                                    "6s: найден признак, жду разрешённый цветовой кадр." if cue is not None else
                                    {"ready":"6s: данные проверены, сейчас нет подходящего признака.",
                                     "loading":"6s: проверяю локальный анализ.",
                                     "missing":"6s: для этой записи анализа пока нет; обычная карта C.",
                                     "pending-alignment":"6s: проверка совмещения не пройдена; только исходная карта C.",
                                     "verified-silent-c-only":"6s: подтверждена практически бесшумная запись; только исходная карта C.",
                                     "stale":"6s: файл устарел; обычная карта C.",
                                     "invalid":"6s: файл не прошёл проверку; обычная карта C.",
                                     "no-supported-cues":"6s: достаточных признаков нет; обычная карта C."}
                                    .get(reason,"6s: ожидаю подтверждения записи C."))
                        if envelope_loader is not None and type(uid) is str:
                            envelope_state,_=envelope_loader.observe(cfg["pilot"],uid)
                            f["_envelope_uid"]=uid
                            f["envelope_status"]=envelope_state
                        if arrangement_loader is not None and type(uid) is str:
                            status_layers,plan_layers=arrangement_loader.observe(cfg["pilot"],uid)
                            f["_arrangement_uid"]=uid
                            f["arrangement_status"]=status_layers
                            if plan_layers is not None:
                                hint=plan_layers.at(f.get("position"))
                                if hint is not None:f["arrangement_candidate"]=hint.public()
                        frame, scene = renderer.render(f, cfg, manual, transport)
                        frame = pilot.paint(frame, f, cfg, scene)
                        if manual and cfg["mode"] == "Фиксированная сцена":
                            with self._lock:
                                if self._state["settings"] is cfg:
                                    self._state["settings"] = cfg | {"scene": scene}
                        f.update(renderer.rhythm.info)
                        f.update(scene=scene, compute=round((time.monotonic() - start)*1000, 2))
                        graph.append([round(x, 2) for x in (*f["bands"], f["flux"], f["envelope"])])
                        # The diagnostic sidecar travels with the delayed frame; never feeds back into rendering.
                        ctx={"track":cfg["pilot"],"position_s":f.get("position"),"generation_s":start}
                        if same_wire_runtime is not None:
                            ctx["same_wire_settings_sha"]=creative_settings_sha
                            try:
                                same_wire_runtime.observe_map(cfg["pilot"],map_uid,mapped=f.get("mapped") is True,
                                    event_epoch=(source,ledger_generation) if source is not None else None)
                                if spatial_enabled and not native_beta and f.get("mapped") is True and map_uid is not None:
                                    same_wire_runtime.observe_width_source(pilot,cfg,map_uid,creative_settings_sha,
                                        direct=f.get("sync_quality") is None and not (anchored_sync and anchor is not None))
                                    ctx["width_transport"]=transport;ctx["width_sparse"]=sparse_transport
                            except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError):pass
                        if source is not None:
                            ctx["map_uid"]=map_uid
                            ctx["cue_ledger_epoch"]=(source,ledger_generation)
                        if policy:
                            ctx["map_epoch"]=token
                            ctx["requested_pilot"]=requested
                            ctx["generation_brightness"]=generation_brightness
                        if anchored_sync and requested==AUTO and anchor is not None:
                            ctx["sync_anchor_epoch"]=anchor.epoch
                            ctx["sync_anchor_uid"]=anchor.uid
                            ctx["sync_generation"]=sync_generation
                            ctx["requested_pilot"]=requested
                            ctx["generation_brightness"]=generation_brightness
                        ctx["frame_id"]=meter.frame(ctx["track"],ctx["position_s"],f,raw_rgb=tuple(frame),context=ctx)
                        if native_session is not None:
                            with self._lock:native_observations.append((start,tuple(frame),dict(f),dict(ctx)))
                        delay.append((start, frame, f | {"graph": list(graph), "_diagnostic":ctx}))
                        steps = round(max(0, cfg["offset"]) / (DT * 1000))
                        if len(delay) > steps:
                            item = delay[-1-steps]
                            if not item[2].get("hold"):
                                # Retain a short attack if the radio is still
                                # busy when its first release frame arrives.
                                with self._lock:
                                    pending = latest[0] if latest else None
                                    keep = (pending and pending[2].get("lit")
                                            and not item[2].get("lit")
                                            and item[0] - pending[0] < .18)
                                    if pending and pending[2].get("pilot_pulse") and item[2].get("pilot_pulse"):
                                        # A partial decay cannot replace the queued crest.
                                        keep = (pending[2].get("lit") and pending[2]["hit"]==item[2]["hit"]
                                                and item[0]-pending[0]<.14)
                                    if not keep:
                                        if pending:
                                            meter.event("skip",pending[2].get("_diagnostic"),reason="queue_overwritten",
                                                        replacement=item[2]["_diagnostic"]["frame_id"])
                                        latest.append(item)
                                        meter.event("queued",item[2].get("_diagnostic"))
                                    else:
                                        meter.event("skip",item[2].get("_diagnostic"),reason="crest_retained")
                                ready.set()
                            else:
                                meter.event("skip",item[2].get("_diagnostic"),reason="hold")
                        else:
                            meter.event("skip",ctx,reason="offset_warmup")
            except Exception as exc:
                errors.append(exc)
            finally:
                if follow:
                    follow.stop.set()
                follow_slot[0]=None
                if anchored_sync:
                    with self._lock:
                        sync_slot["valid"]=False;sync_slot["generation"]+=1
                ready.set()

        worker = threading.Thread(target=produce, daemon=True)
        worker.start()
        last, next_send = None, 0.
        active_gradient = None
        quiet_native=None  # baseline native bookkeeping, but hardware never given the animation
        last_plain_fill=None
        unavailable = False
        recent_calibration = getattr(self, "_palette_bulk_latency", None)
        last_bulk = (recent_calibration[1] if recent_calibration
                     and time.monotonic() - recent_calibration[0] <= 300. else None)
        last_bulk_at = recent_calibration[0] if last_bulk is not None else None
        last_decorative_end = None
        decorative_bulk_allowed = True
        large_bulk = None
        compact_samples = deque(maxlen=3)
        compact_sample_at = None
        bench = getattr(self,"_transport_bench",{})
        current = time.monotonic()
        # Persisted measurement is only a conservative prior; the fast path
        # still needs recent measured actual transfers in this session.
        measured_compact = recent_bench(bench.get("zones12",[]),current,12*3600.)
        measured_fill = recent_bench(bench.get("fill",[]),current,12*3600.)
        recovery_bulk = max((r[1] for r in measured_compact),default=0.) or None
        recovery_fill = max((r[1] for r in measured_fill),default=0.) or None
        if measured_compact and current-measured_compact[-1][0]>300.:
            recovery_bulk *= 1.10
        if measured_fill and current-measured_fill[-1][0]>300.:
            recovery_fill *= 1.10
        recovery_allowed=True
        held_spatial=None
        spatial_lease=None
        early_seen=set()
        if spatial_enabled:
            from spatial_dwell_025 import Lease, shape as dwell_shape
        def spatial_done(context,reason):
            nonlocal spatial_lease
            if spatial_lease is not None:
                at=time.monotonic()
                meter.event("spatial_dwell_end",context,reason=reason,
                    from_ack_s=spatial_lease.opened,elapsed_ms=round((at-spatial_lease.opened)*1000),
                    continuations=spatial_lease.continuations)
                spatial_lease=None
        last_visual=None
        compact_verified = recent_bench(bench.get("zones12",[]),current,120.)
        if compact_verified:
            compact_samples.extend(row[1] for row in compact_verified)
            compact_sample_at=compact_verified[-1][0]
        bench_large=[]
        for name in ("pairs22","steps12","alternate11"):
            samples=recent_bench(bench.get(name,[]),current)
            if len(samples)>=3:
                bench_large.append((min(x[2] for x in samples),max(x[1] for x in samples),samples[-1][0]))
        sender_epoch=None
        sender_sync_generation=None
        last_applied_brightness=None
        # Explicit aged priors from actual compact/manual AND independent
        # rapid ordinary ACKs. No new probe writes, no delayed recovery used.
        # If prior absent/expired, preserve original cold-start path.
        bootstrap_prior=None
        if policy and recovery_bulk is None and type(self.proxy) is Proxy:
            from compact_bootstrap_0213 import load as load_bootstrap
            passive=getattr(meter,"passive_timing",None)
            bootstrap_prior=load_bootstrap(self.device,current)
            if bootstrap_prior is None and passive is not None:bootstrap_prior=passive.prior(current)
            if bootstrap_prior is not None:
                recovery_bulk=bootstrap_prior.entry_estimate
                policy.lane(1).prior=(bootstrap_prior.stamp,bootstrap_prior.bulk_tail)
                policy.compact_bootstrap_restore=(bootstrap_prior.stamp,bootstrap_prior.restore_tail)
                policy.compact_bootstrap_runs=frozenset(bootstrap_prior.allowed_runs) if bootstrap_prior.allowed_runs else None
                meter.event("compact_bootstrap_prior",basis=bootstrap_prior.basis,eligible_runs=list(bootstrap_prior.allowed_runs),
                            bulk_ms=round(1000*bootstrap_prior.bulk_tail),
                            restore_ms=round(1000*bootstrap_prior.restore_tail),
                            manual_n=bootstrap_prior.manual_n,rapid_n=bootstrap_prior.rapid_n,
                            age_s=round(current-bootstrap_prior.stamp))
        if policy:
            # Trusted manual/historical priors are hints, never fresh ACKs to reopen a blocked lane.
            for name,rows in bench.items():
                for stamp,seconds,count in recent_bench(rows,current,12*3600):
                    lane=policy.lane("fill" if name=="fill" else packet_bin(count))
                    if lane.prior is None or seconds>lane.prior[1]:
                        lane.prior=(stamp,seconds)

        def current_frame(context, bri, *, after_ack=False):
            # Never continue using an old controller's passive timing if
            # this exact device binding changes while Sync is running.
            passive=getattr(meter,"passive_timing",None)
            if passive is not None and type(self.proxy) is Proxy and self.proxy.transport_identity!=passive.device:
                raise RuntimeError("Пассивные замеры: изменилось подтверждённое устройство; Sync остановлен.")
            # An MPRIS pause/seek/track transition invalidates queued frames
            # immediately on observation, even if scheduler V2 is disabled.
            if context.get("sync_anchor_epoch") is not None:
                reader=follow_slot[0]
                obs=reader.view[2] if reader is not None else None
                now=time.monotonic()
                anchored_ok=anchor_allows(context,obs,now) and not stop.is_set()
                with self._lock:
                    anchored_ok=(anchored_ok and sync_slot["valid"] and sync_slot["generation"]==context.get("sync_generation")
                                 and self._state["settings"].get("pilot")==context.get("requested_pilot")
                                 and self._state["brightness"]==bri==context.get("generation_brightness"))
                if not anchored_ok:
                    meter.event("stale_ack" if after_ack else "skip",context,reason="stale_player_anchor")
                    return False
            if not policy:return True
            with self._lock:
                ok=(policy.epoch.valid(context.get("map_epoch")) and not stop.is_set()
                    and self._state["settings"].get("pilot")==context.get("requested_pilot")
                    and self._state["brightness"]==bri==context.get("generation_brightness"))
            if not ok: meter.event("stale_ack" if after_ack else "skip",context,reason="stale_epoch_or_setting")
            return ok

        ctx={}
        shaper=TransitionShaper()
        try:
            while not stop.is_set():
                ready.wait(.1)
                ready.clear()
                if errors:
                    raise errors[0]
                if not latest:
                    if not worker.is_alive():
                        return
                    continue
                if stop.wait(max(0., next_send - time.monotonic())):
                    break
                with self._lock:
                    # A missing/unverified map can clear a pending frame while
                    # the original send-rate wait is in progress.
                    if not latest:
                        continue
                    start, frame, features = latest.pop()
                    brightness = self._state["brightness"]
                    color_separation = self._state["settings"].get("color_separation") is True
                    extra_smoothing = self._state["settings"].get("extra_smoothing") is True
                ctx=features.get("_diagnostic",{})
                creative_wire=None;creative_prediction=None
                fresh_epoch=False
                if ctx.get("sync_generation") is not None:
                    if not current_frame(ctx,brightness):continue
                    if sender_sync_generation!=ctx["sync_generation"]:
                        if not policy:
                            last=None;last_visual=None;held_spatial=None;unavailable=False
                            last_decorative_end=None;shaper=TransitionShaper()
                            weak_sent.clear();pitch_sent.clear()
                        sender_sync_generation=ctx["sync_generation"]
                if policy:
                    if not current_frame(ctx,brightness): continue
                    token=ctx["map_epoch"]
                    fresh_epoch=token!=sender_epoch
                    if fresh_epoch:
                        # Preserve native hardware-mode knowledge and inter-command dwell.
                        last=None;last_visual=None;held_spatial=None;unavailable=False
                        last_decorative_end=None;shaper=TransitionShaper()
                        weak_sent.clear()
                        pitch_sent.clear()
                        spatial_done(ctx,"epoch")
                        early_seen.clear()
                        sender_epoch=token
                ledger_epoch=ctx.get("cue_ledger_epoch")
                bass_sent.reset(ledger_epoch);arrangement_sent.reset(ledger_epoch);primary_sent.reset(ledger_epoch)
                # Optional native accent replaces only an already planned
                # ordinary window, not the C producer or its rhythm. If
                # any binding/ACK/source fails, never perform a stale dark
                # return. The default and all uncalibrated sessions stay on
                # the exact former sender path.
                if native_session is not None and not active_gradient and quiet_native is None and not unavailable:
                    reader=follow_slot[0]
                    anchor=reader.view[2] if reader is not None else None
                    position=anchor.expected(time.monotonic()) if anchor is not None else None
                    with meter.lock:
                        actual_prior=dict(meter.last_ack or {})
                    cue=native_session.pick(ctx,features,actual_prior,position)
                    if cue is not None:
                        def native_read():
                            if not current_frame(ctx,brightness):return None
                            reader=follow_slot[0]
                            obs=reader.view[2] if reader is not None else None
                            pos=obs.expected(time.monotonic()) if obs is not None else None
                            if pos is None:return None
                            with self._lock:
                                if self._state["settings"]!=native_session.settings or self._state["brightness"]!=3:return None
                                records=tuple(native_observations)
                            if room is None or room.snapshot()!=room_snapshot:return None
                            return pos,records
                        def native_original_fill(raw,ff):
                            zz=[quantize(x,brightness) for x in raw]
                            if not ff.get("direct_fill") or ff.get("stride",1)!=1 or len(set(zz))!=1:return None,zz
                            art=color_separation and "composition_kind" in ff
                            code=extra_fill(zz[0],ff) if art else entry_fill(zz[0],ff) if color_separation else zz[0]
                            return code,zz
                        def native_event(kind,context,**info):
                            meter.event(kind,context,**info)
                            if kind=="native_music_entry":self.update(zones_kind="native",native_accent_status="β: native ACK; жду подтверждённый исходный удар.")
                        result=native_session.execute(cue,ctx,native_read,native_original_fill,stop,event=native_event)
                        if result["outcome"]=="success":
                            _,_,target_f,target_ctx,target_zones=result["target"]
                            c=cue["expected_rgb"];receipt=result["receipt"]
                            # Private Rust marks are not ordinary lane
                            # latency samples. Record actual tagged ACK,
                            # estimated host time from the measured span.
                            stamps={m.get("step"):m.get("ms") for m in receipt.get("marks",())}
                            host_ack=result["ack_host"]
                            dt=max(0.,(stamps.get("fill_ack",0)-stamps.get("fill_request_start",0))/1000)
                            sent=host_ack-dt
                            meter.event("native_music_accent_ack",target_ctx,cue_id=cue["cue_id"],marks=receipt.get("marks"),phase="host commits; optical unknown")
                            meter.ack(target_ctx,"fill",(c,)*LEDS,brightness,sent,at=host_ack,transport_ok=False)
                            spatial_done(target_ctx,"native_music_accent")
                            if current_frame(target_ctx,brightness,after_ack=True):
                                policy.ack(target_ctx["map_epoch"],fill_key(c,brightness))
                                last=list(target_zones);last_visual=(c,)*LEDS
                                last_applied_brightness=brightness;held_spatial=None;last_plain_fill=None
                                next_send=sent+FRAME_INTERVAL
                                with self._lock:
                                    if latest and latest[-1][2].get("_diagnostic",{}).get("frame_id",0)<=target_ctx.get("frame_id",0):latest.clear()
                                self.update(features=target_f,zones=[c]*len(target_zones),zones_kind="actual",color=c[1:],
                                            native_accent_status="β: исходный тёмный DOOD подтверждён.")
                            else:
                                policy.ack(None,None);last=None;last_visual=None
                            continue
                        if result["outcome"]=="cancelled":
                            # A confirmed known static cancellation, not
                            # the old protected dark cue. Reacquire old
                            # sender state; never replay native or stale cue.
                            policy.ack(None,None);last=None;last_visual=None;held_spatial=None;last_plain_fill=None
                            spatial_done(ctx,"native_music_cancel")
                            meter.event("native_music_cancelled",ctx,cue_id=cue["cue_id"],receipt=result["receipt"])
                            self.update(zones=["#010201"]*12,zones_kind="actual",native_accent_status="β: отменено, подтверждён неподвижный цвет.")
                            continue
                gates={}
                fine_measure=None
                def gate(name,passed):
                    gates[name]=bool(passed)
                    return passed
                zones = [quantize(rgb, brightness) for rgb in frame]
                base_colors = tuple(zones)
                stride = features.get("stride",1)
                if 'ai_fifth' in features:
                    zones=accent_pixels(zones[0],features)
                elif 'ai_omit' in features:
                    stride=3
                    zones=accent_pixels(zones[0],features)
                elif 'ai_trail' in features:
                    zones=[quantize(pixel,brightness) for pixel in trail_pixels(features['ai_trail'])]
                elif 'ai_pair' in features:
                    stride=2
                    zones=pair_pixels(zones[0],features['ai_pair'])
                elif stride>1:
                    zones = spaced_pixels(zones,stride,features.get("white_gap",0),brightness)
                original_art = color_separation and "composition_kind" in features
                art_input = dim_trail(expand(zones),base_colors,features) if original_art else ()
                target, pattern = composition(art_input,features,fine=True) if original_art else ((),None)
                track=ctx.get("track")
                if spatial_lease is not None and spatial_lease.token!=(sender_epoch,brightness):
                    spatial_done(ctx,"brightness")
                if weak_enabled and track!=weak_track:
                    weak_sent.clear()
                    weak_track=track
                amount=effective_smoothness(self.track_smoothness.value(track),extra_smoothing) if original_art else 0
                if extra_smoothing and original_art:
                    features["global_smoothness_extra"]=5
                shaper.start_frame(track,amount)
                smoothed_compact=None
                if original_art and amount:
                    # Prepare both views on the same playhead, not at
                    # different moments of the blocking radio transaction.
                    if target:
                        target=shaper.shape("fine",art_input,target,pattern,features)
                    compact_raw,compact_pattern=composition(expand(zones),features)
                    smoothed_compact=shaper.shape("compact",expand(zones),compact_raw,compact_pattern,features)
                features["transition_smoothness"]=amount
                self.update(composition_zones=list(target) if pattern else [],composition_pattern=PATTERN_NAMES.get(pattern,""))
                original_pixels=expand(zones)
                meter.intent(ctx,target if pattern else original_pixels,brightness,pattern,source=original_pixels)
                speed = features.get("native_gradient")
                variant = features.get("gradient_variant",0)
                silence_veto=(features.get("_silence_veto_optional") is True and time.monotonic()-start<=.24)
                if silence_veto:
                    spatial_done(ctx,"verified_silent_interior")
                    held_spatial=None
                    meter.event("mapped_silence",ctx,reason="verified_silent_interior",optional_only=True)
                fade=pulse=None
                smooth_now=False
                if envelope_loader is not None and not silence_veto:
                    _,extra_plan=envelope_loader.current(track,features.get("_envelope_uid"))
                    if extra_plan is not None:
                        fade,pulse=extra_plan.at(ctx.get("position_s"))
                        smooth_now=calm_smooth and pulse is None and extra_plan.calm_at(ctx.get("position_s"))
                if self.proxy and speed and not unavailable and quiet_fade and envelope_loader is not None:
                    signature=(track,ctx.get("map_epoch"),speed,brightness,variant)
                    where=ctx.get("position_s")
                    at=time.monotonic()
                    plan_ok=eligible_quiet(features,where,at-start,fade)
                    # A quiet waveform is only an optional envelope cue. In
                    # particular, a native C scene is an existing mandatory
                    # controller operation, not free software-fill time.
                    # Never substitute an unvalidated fill for protected
                    # native C or acknowledge a native lease that did not run.
                    if plan_ok and mandatory_cue(features):
                        if active_gradient is None:
                            meter.event("scheduler_veto",ctx,reason="quiet_fade_protected_native")
                        plan_ok=False
                    continuing=(quiet_native is not None and quiet_native["key"]==signature)
                    taking=(active_gradient is None and plan_ok and uniform_native_fade_input(zones,features))
                    if continuing or taking:
                        if taking:
                            # Substitute only when the old engine would start the
                            # native interval, never seize a running firmware mode.
                            first=zones[0]
                            next_rgb=fade_color(first,fade.scale_at(where))
                            if next_rgb is not None:
                                quiet_native=dict(key=signature,base=first,last=None,at=-1000,count=0,scale=1.)
                        if quiet_native is not None:
                            quiet_notice={}
                            if plan_ok and quiet_native["count"]<3 and at-quiet_native["at"]>=1.15:
                                scale=min(quiet_native["scale"],fade.scale_at(where))
                                color=fade_color(quiet_native["base"],scale)
                                if color is not None and color!=quiet_native["last"]:
                                    if self.proxy.api("status")!=self.device:
                                        raise RuntimeError("Потеряно соединение с гирляндой")
                                    if not current_frame(ctx,brightness):continue
                                    if not eligible_quiet(features,where,time.monotonic()-start,fade):continue
                                    if last is None and active_gradient is None:
                                        self.proxy.api("diy",on=True,keep=True)
                                    if not current_frame(ctx,brightness):continue
                                    ObservedProxy(self.proxy,meter,ctx,brightness).api(
                                        "diy_fill",leds=LEDS,rgb=color[1:],brightness=brightness)
                                    spatial_done(ctx,"quiet_fade")
                                    quiet_native.update(last=color,at=time.monotonic(),count=quiet_native["count"]+1,scale=scale)
                                    if active_gradient is None:
                                        # Retain the original native lease in
                                        # the scheduler, not in the controller.
                                        active_gradient=(speed,brightness,variant)
                                        policy.ack(token,("native",speed,brightness,variant))
                                        last=None;last_visual=None
                                    meter.event("quiet_fade_ack",ctx,digital_rgb=color,
                                                relative_step=scale)
                                    quiet_notice["envelope_reaction_last"]={"kind":"fade","track":track,
                                        "position_s":where,"rgb":color}
                            if active_gradient is not None:
                                meter.event("skip",ctx,reason="quiet_native_hold")
                                self.update(features=features,zones=[quiet_native["last"]]*len(zones),
                                            zones_kind="actual",color=quiet_native["last"][1:],latency=None,**quiet_notice)
                                continue
                if self.proxy and speed and not unavailable:
                    if quiet_native is not None:
                        # A new source/epoch/gradient cannot inherit a silent lease.
                        quiet_native=None
                    if (policy and fresh_epoch) or active_gradient != (speed,brightness,variant):
                        if self.proxy.api("status") != self.device:
                            raise RuntimeError("Потеряно соединение с гирляндой")
                        if stop.is_set():
                            break
                        if not current_frame(ctx,brightness): continue
                        if active_gradient is None:
                            self.proxy.api("diy",on=False,keep=True)
                        last = None
                        last_visual=None
                        try:
                            if not current_frame(ctx,brightness): continue
                            native_gradient(ObservedProxy(self.proxy,meter,ctx,brightness,variant),brightness,speed,variant)
                            spatial_done(ctx,"native")
                            active_gradient = (speed,brightness,variant)
                            if policy: policy.ack(token,("native",speed,brightness,variant))
                        except RuntimeError:
                            # A rejected scene falls back to the software intro.
                            unavailable = True
                            if policy: policy.ack(None,None)
                    if not unavailable:
                        if (policy or ctx.get("sync_anchor_epoch") is not None) and not current_frame(ctx,brightness,after_ack=True): continue
                        meter.event("skip",ctx,reason="protected_native")
                        features["pilot_status"] += " · Градиент 4C"
                        self.update(features=features,zones=zones,zones_kind="native",color=zones[0][1:],latency=None)
                        continue
                if speed and unavailable:
                    features["pilot_status"] += " · Программный градиент"
                # Leave a transmission slot free for the next low note.
                if features.get("reserve_bass") and last is not None:
                    meter.event("skip",ctx,reason="reserve_bass")
                    self.update(features=features)
                    continue
                wire_restore=False
                if policy and features.get("direct_fill") and len(set(zones))==1:
                    # Native fills can carry a tint even when source RGB repeats.
                    # Its protected shape is the original target, with no transition synthesis.
                    expected_fill=(extra_fill(zones[0],features) if original_art else
                                   entry_fill(zones[0],features) if color_separation else zones[0])
                    wire_restore=(policy.restore(token,fill_key(expected_fill,brightness),features)
                                  or last_applied_brightness!=brightness)
                if (not wire_restore and original_art and held_spatial and features.get("direct_fill") and len(set(zones))==1
                        and zones!=last and hold_same_intensity(held_spatial[0],zones[0],features,held_spatial[1]-time.monotonic())):
                    meter.event("skip",ctx,reason="held_spatial")
                    # Only omit a hue-only overwrite for a fraction of a
                    # second; leave raw last unchanged so the next due frame
                    # restores its original color. Never suppress intensity.
                    self.update(features=features)
                    continue
                repeat_art=False
                if (not silence_veto and zones==last and original_art and self.proxy and not active_gradient and not speed
                        and decorative_bulk_allowed and recovery_allowed and features.get("direct_fill")
                        and len(set(zones))==1):
                    at=time.monotonic()
                    elapsed=at-last_decorative_end if last_decorative_end is not None else 1000.
                    if gate("repeat_recovery",recovery_slot(features,recovery_bulk,recovery_fill,at-start,last is not None,elapsed)):
                        compact=smoothed_compact if smoothed_compact is not None else composition(expand(zones),features)[0]
                        # Meaningful color-only frame (not an identical or
                        # unnecessary transmission), with untouched intensity.
                        repeat_art=(compact!=tuple(expand(zones)) and compact!=last_visual)
                if zones == last and not repeat_art and not wire_restore:
                    meter.event("skip",ctx,reason="dedup",gates=dict(gates),recovery_allowed=recovery_allowed,
                                decorative_allowed=decorative_bulk_allowed)
                    self.update(features=features)
                    continue
                sent_at = time.monotonic()
                decorative = None
                fill_color = None
                weak_patch = None
                pitch_patch = None
                primary_patch = None
                wave_patch = None
                arrangement_patch = None
                additional_pixels = None
                extra_mode = None
                recovery_conversion = False
                dwell_patch=None
                if self.proxy:
                    if self.proxy.api("status") != self.device:
                        raise RuntimeError("Потеряно соединение с гирляндой")
                    if stop.is_set():
                        break
                    if not current_frame(ctx,brightness): continue
                    if last is None and (not policy or not policy.wire or policy.wire[0] not in ("fill","bulk")):
                        self.proxy.api("diy", on=True, keep=True)
                    if stop.is_set():
                        break
                    sent_at = time.monotonic()
                    if not current_frame(ctx,brightness): continue
                    uniform_fill = features.get("direct_fill") and len(set(zones))==1
                    # For optional fill→bulk decoration, need another two
                    # seconds before the next known hit after accounting for
                    # queue age. A recent slow bulk disables that conversion
                    # until a normal fast bulk succeeds; a slow decoration
                    # disables future conversions for this session.
                    kick_age = features.get("kick_age")
                    next_kick = features.get("next_kick")
                    current_hint = (type(kick_age) in (int,float) and type(next_kick) in (int,float)
                                   and kick_age >= 60 and next_kick >= 200 + 100*(sent_at-start))
                    allow_uniform = (uniform_fill and last is not None and decorative_bulk_allowed
                                     and not active_gradient and not speed and current_hint
                                     and sent_at-start <= .25
                                     and last_bulk is not None and last_bulk <= .40
                                     and (last_decorative_end is None or sent_at-last_decorative_end >= 2.))
                    protected = any(features.get(key) for key in ("drum","impact","lit","whole"))
                    if original_art and not active_gradient and not speed:
                        if uniform_fill:
                            elapsed=sent_at-last_decorative_end if last_decorative_end is not None else 1000.
                            # Original full-strip impacts never wait for a new
                            # spatial transmission. A fine pattern only uses
                            # a measured, equally large original bulk transfer.
                            needed=len(runs(target)) if target else 0
                            fine_measure=min((m for m in bench_large+([large_bulk] if large_bulk else [])
                                              if (packet_bin(m[0])==packet_bin(needed) if policy else m[0]>=needed) and sent_at-m[2]<=300.),
                                             key=lambda m:m[1],default=None)
                            if (decorative_bulk_allowed and fine_measure and needed>12
                                    and gate("fine",slot(features,fine_measure[1],sent_at-start,last is not None,elapsed,fine=True))):
                                if target!=tuple(expand(zones)):decorative=target
                            else:
                                recovery_ok = recovery_allowed and gate("recovery",recovery_slot(features,recovery_bulk,recovery_fill,sent_at-start,last is not None,elapsed))
                                if decorative_bulk_allowed and (gate("regular",slot(features,last_bulk,sent_at-start,last is not None,elapsed))
                                    or (last_bulk_at is not None and sent_at-last_bulk_at<=300.
                                        and gate("entrance",entrance_slot(features,last_bulk,sent_at-start,last is not None,elapsed)))
                                    or recovery_ok
                                    or (last is not None and compact_sample_at is not None
                                        and sent_at-compact_sample_at<=120.
                                        and gate("fast",fast_compact(compact_samples,features,sent_at-start)))):
                                    candidate=smoothed_compact if smoothed_compact is not None else composition(expand(zones),features)[0]
                                    if candidate!=tuple(expand(zones)):
                                        decorative=candidate
                                        recovery_conversion=recovery_ok
                        elif target and target!=tuple(expand(zones)):
                            decorative=target
                    elif color_separation and "tone_band" in features and not active_gradient and not speed:
                        if uniform_fill:
                            elapsed = sent_at-last_decorative_end if last_decorative_end is not None else 1000.
                            allow_new = decorative_bulk_allowed and gate("quiet",quiet_bulk_slot(features,last_bulk,sent_at-start,last is not None,elapsed))
                            if allow_new:
                                decorative = tone_zones(expand(zones),features,allow_uniform=True)
                        else:
                            decorative = tone_zones(expand(zones),features)
                    if (not original_art and decorative is None and color_separation and not protected and not speed and not active_gradient
                            and (not uniform_fill or allow_uniform)):
                        decorative = propose_zones(expand(zones),features,allow_uniform=bool(allow_uniform))
                    # Existing C nonuniform/native payloads remain intact.
                    if silence_veto and uniform_fill:decorative=None;recovery_conversion=False
                    veto=None
                    if policy and uniform_fill and decorative is not None:
                        # Only optional fill->bulk. Never veto the original C native/diy/dip command.
                        at=time.monotonic()
                        count=len(runs(decorative))
                        veto=policy.deadline(features,start,at,count,recovery_fill)
                        with self._lock:
                            newer=latest[0] if latest else None
                            preempt=(newer and newer[0]>start and
                                     newer[2].get("_diagnostic",{}).get("map_epoch")==token and mandatory_cue(newer[2]))
                        if preempt and not mandatory_cue(features):
                            meter.event("skip",ctx,reason="newer_protected_cue")
                            continue
                        if veto!="allow":
                            meter.event("scheduler_veto",ctx,reason=veto,target_runs=count)
                            decorative=None;recovery_conversion=False
                    if uniform_fill and (original_art or color_separation):
                        meter.event("slot_evaluated" if decorative is not None else "slot_rejected",ctx,
                                    reason=(veto if policy and veto and veto!="allow" else slot_reason(features,gates,recovery_bulk,recovery_fill,
                                                       decorative_bulk_allowed,recovery_allowed,sent_at-start,
                                                       bool(target and target!=tuple(expand(zones))) if original_art else True))
                                           if decorative is None else "selected",
                                    gates=dict(gates),queue_age_ms=round(1000*(sent_at-start),2),
                                    bulk_budget_s=recovery_bulk,fill_budget_s=recovery_fill,
                                    decorative_allowed=decorative_bulk_allowed,recovery_allowed=recovery_allowed,
                                    last_bulk_s=last_bulk,fine_reference_s=(fine_measure[1] if original_art and not active_gradient and not speed and fine_measure else None),
                                    protected_hit=bool(protected),target_runs=len(runs(target)) if target else None,
                                    kick_age_cs=kick_age,next_kick_cs=next_kick)
                    calibrated_count=0
                    # Calculate optional hue-only composition before the final Bluetooth deadline.
                    # Original approved geometry remains the scheduler's baseline.
                    if (not silence_veto and decorative is not None and not speed and not active_gradient and not stop.is_set()
                            and (room_bounds is not None or catalog_mode!="off")):
                        if catalog_mode!="off":
                            additional_pixels,extra_mode=compose_catalog(
                                decorative,features,catalog_mode,spatial_approved=True,protected=bool(protected))
                        if extra_mode is None and room_bounds is not None:
                            additional_pixels,extra_mode=compose_room(
                                decorative,features,room_bounds,enabled=True,spatial_approved=True,protected=bool(protected))
                        if extra_mode is None:
                            additional_pixels=None
                        elif additional_pixels is not None and calibration_pairs and not mandatory_cue(features):
                            additional_pixels,calibrated_count=apply_calibrated_bulk(
                                additional_pixels,decorative,calibration_pairs,enabled=True,protected=bool(protected))
                    if (not silence_veto and pitch_enabled and decorative is not None and not active_gradient and not speed
                            and not stop.is_set() and not calibrated_count):
                        plan=pitch_plans.get((ctx.get("track"),features.get("instrument_reaction_uid")))
                        if plan is not None and len(pitch_sent)<256:
                            base=additional_pixels if additional_pixels is not None else decorative
                            try:
                                patch=accent_instrument_bulk(base,features,plan,
                                    position=ctx.get("position_s"),age=time.monotonic()-start,
                                    room=pitch_room,spatial_approved=True,
                                    protected=bool(protected) or mandatory_cue(features),
                                    blocked=bool(weak_enabled and features.get("weak_mix_texture")))
                                if patch is not None and patch.key not in pitch_sent:
                                    pitch_patch=patch
                                    additional_pixels=patch.pixels
                            except Exception:
                                # The optional hue layer must never interrupt original playback.
                                pitch_patch=None
                                features["instrument_reaction_status"]="Высота вокала: этот кадр не прошёл проверку."
                    if (not silence_veto and primary_loader is not None and decorative is not None and not active_gradient and not speed
                            and not calibrated_count and not stop.is_set() and len(primary_sent)<primary_sent.limit
                            and (last_primary_ack is None or time.monotonic()-last_primary_ack>=4.)
                            and features.get("primary_reaction_candidate") is not None):
                        track=ctx.get("track")
                        uid=features.get("primary_reaction_uid")
                        _,plan=primary_loader.current(track,uid)
                        previous=pitch_plans.get((track,features.get("instrument_reaction_uid")))
                        old_window=previous.at(ctx.get("position_s")) if previous is not None else None
                        if plan is None or old_window is not None:
                            meter.event("_primary_gate",ctx,reason="stale_plan" if plan is None else "old_window")
                        if plan is not None and old_window is None:
                            base=additional_pixels if additional_pixels is not None else decorative
                            try:
                                patch=accent_instrument_bulk(base,features,plan,
                                    position=ctx.get("position_s"),age=time.monotonic()-start,
                                    room=pitch_room,spatial_approved=True,
                                    protected=bool(protected) or mandatory_cue(features),
                                    blocked=bool(weak_enabled and features.get("weak_mix_texture")))
                                if patch is not None and primary_sent.may_send(patch.key):
                                    primary_patch=patch
                                    additional_pixels=patch.pixels
                                else:
                                    meter.event("_primary_gate",ctx,reason="already_acked" if patch else
                                                "weak_priority" if weak_enabled and features.get("weak_mix_texture") else "not_eligible_patch")
                            except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError):
                                primary_patch=None
                                meter.event("_primary_gate",ctx,reason="proposal_error")
                                features["primary_reaction_status"]="6s: необязательный оттенок пропущен."
                    elif features.get("primary_reaction_candidate") is not None:
                        meter.event("_primary_gate",ctx,reason=("native" if active_gradient or speed else
                            "no_approved_bulk" if decorative is None else "calibrated_palette_priority" if calibrated_count else
                            "stop" if stop.is_set() else "limit" if len(primary_sent)>=primary_sent.limit else "cooldown"))
                    if policy and uniform_fill and decorative is not None:
                        # Journaling/planning may have taken the final slice of slack.
                        final_veto=policy.deadline(features,start,time.monotonic(),len(runs(decorative)),recovery_fill)
                        if final_veto!="allow":
                            meter.event("scheduler_veto",ctx,reason=final_veto,stage="commit")
                            if primary_patch is not None:meter.event("_primary_gate",ctx,reason="commit_veto")
                            decorative=None;recovery_conversion=False
                            additional_pixels=None;extra_mode=None;calibrated_count=0;pitch_patch=None;primary_patch=None
                    if repeat_art and decorative is None:
                        meter.event("skip",ctx,reason="slot_closed_after_link_check")
                        # Queue aged while checking the link; don't send a
                        # redundant baseline fill if the slot has closed.
                        self.update(features=features)
                        continue
                    if uniform_fill and decorative is None:
                        fill_color = extra_fill(zones[0],features) if original_art else entry_fill(zones[0],features) if color_separation else zones[0]
                        if original_art and amount:
                            fill_color=shaper.shape("fill",(zones[0],),(fill_color,),"fill-accent",features)[0]
                        if policy:
                            key=fill_key(fill_color,brightness)
                            if not current_frame(ctx,brightness): continue
                            if policy.exact(token,key):
                                meter.event("skip",ctx,reason="exact_wire_repeat")
                                last=zones
                                self.update(features=features)
                                continue
                        if ctx.get("sync_anchor_epoch") is not None and not current_frame(ctx,brightness): continue
                        if (smooth_now and not active_gradient and not speed and last_plain_fill is not None
                                and last_plain_fill[0]==token and policy.wire==last_plain_fill[1]
                                and policy.wire[2]==brightness
                                and hold_hue(features,fill_color,policy.wire[1],time.monotonic()-last_plain_fill[2])):
                            meter.event("skip",ctx,reason="calm_hold_hue")
                            self.update(features=features)
                            continue
                        if (spatial_lease is not None and target and color_separation and not wire_restore
                                and not active_gradient and not speed
                                and pulse is None and fade is None and not smooth_now
                                and not any(features.get(k) for k in ("weak_mix_texture","instrument_reaction_candidate",
                                    "instrument_cue","primary_reaction_candidate","arrangement_candidate"))
                                and not (pitch_enabled and (old_pitch_plan:=pitch_plans.get((track,features.get("instrument_reaction_uid")))) is not None
                                    and old_pitch_plan.at(ctx.get("position_s")) is not None)
                                and not stop.is_set()):
                            now=time.monotonic()
                            # Only the existing measured one-packet lane may prolong the motif.
                            # Every budget change still follows the original fill's exact RGB multiset.
                            direct_budget=policy.lane("fill").budget(now)
                            if direct_budget is None:direct_budget=recovery_fill
                            if strict_guard is not None and strict_worker is not None:
                                strict_frame_key=features.get("_strict_c_barrier_key")
                                strict_status=strict_worker.status(strict_frame_key)
                                if strict_status=="loading":
                                    # Opt-in only: while generating the in-memory
                                    # source veto plan, retain the already due
                                    # original fill and do not extend optional dwell.
                                    planned=None
                                    features["strict_c_priority_reason"]="strict-barrier-loading"
                                    meter.event("strict_c_priority",ctx,reason="strict-barrier-loading",cadence_authority=False)
                                else:
                                    barrier=strict_worker.current(strict_frame_key)
                                    decision=strict_guard.evaluate(spatial_lease,barrier,features,(token,brightness),start,now,
                                        fill_color,target,policy.lane(1).budget(now),direct_budget,
                                        uid=ctx.get("map_uid"),sensitivity=strict_frame_key[1] if type(strict_frame_key) is tuple else None,
                                        current=current_frame(ctx,brightness))
                                    planned=decision.proposal
                                    features["strict_c_priority_reason"]=decision.reason
                                    if decision.reason!="legacy-veto":meter.event("strict_c_priority",ctx,reason=decision.reason,
                                        cadence_authority=False,cutoff_s=decision.cutoff_s)
                            else:
                                planned=spatial_lease.plan(features,(token,brightness),start,now,fill_color,target,policy.lane(1).budget(now),direct_budget)
                            if planned is not None and current_frame(ctx,brightness):
                                with self._lock:
                                    newer=latest[0] if latest else None
                                    preempt=(newer and newer[0]>start and
                                        newer[2].get("_diagnostic",{}).get("map_epoch")==token and mandatory_cue(newer[2]))
                                if preempt:
                                    meter.event("skip",ctx,reason="newer_protected_cue")
                                    continue
                                if planned[0]=="hold":
                                    meter.event("skip",ctx,reason="spatial_dwell_same_budget")
                                    # Preserve the cheap fill cadence without writing redundant bytes,
                                    # and do not advance the last/raw identity on a withheld fill.
                                    next_send=sent_at+(.10 if features.get("ai_expressive") and stride==1 else FRAME_INTERVAL)
                                    self.update(features=features)
                                    continue
                                proposal=planned[1]
                                count=len(runs(proposal))
                                if count<=14 and policy.deadline(features,start,time.monotonic(),count,recovery_fill)=="allow":
                                    dwell_patch=decorative=proposal
                    if uniform_fill and decorative is None:
                        if plan_worker is not None and features.get("_spatial_early_window") is not None and not speed and not active_gradient:
                            window=features["_spatial_early_window"]
                            key_early=(token,window.start)
                            if len(early_seen)<2048 and (key_early,"eligible") not in early_seen:
                                at=time.monotonic()
                                if wire_restore or fade is not None or pulse is not None or smooth_now:
                                    verdict,detail="priority",None
                                else:
                                    verdict,detail=spatial_witness(window,features,ctx,target,fill_color,at,
                                        meter.ack_evidence.envelope(at),policy)
                                decision=(key_early,verdict)
                                if decision not in early_seen:
                                    early_seen.add(decision)
                                    meter.event("spatial_early_shadow",ctx,reason=verdict,
                                        window=window.public(),evidence=detail,transmitted=False)
                        if policy: wire_start=time.monotonic()
                        ObservedProxy(self.proxy,meter,ctx,brightness).api("diy_fill",leds=LEDS,rgb=fill_color[1:],brightness=brightness)
                        spatial_done(ctx,"protected" if mandatory_cue(features) else "ordinary_fill")
                        if calm_smooth:last_plain_fill=(token,key,time.monotonic())
                    else:
                        payload=decorative if decorative is not None else expand(zones)
                        if policy:
                            key=bulk_key(payload)
                            if not current_frame(ctx,brightness): continue
                            if policy.exact(token,key):
                                meter.event("skip",ctx,reason="exact_wire_repeat")
                                last=zones
                                self.update(features=features)
                                continue
                        # 'payload' and 'key' above are the original scheduler's
                        # approved, pre-decoration wire identity. Use them for
                        # exact-repeat, lane/deadline and restoration decisions.
                        # Telemetry and displayed LEDs record the actual ACK.
                        weak_cue=features.get("weak_mix_texture") if weak_room is not None else None
                        if (not silence_veto and weak_cue and not stop.is_set() and not active_gradient and not speed
                                and weak_usable(features,weak_cue,time.monotonic()-start)):
                            weak_id=(weak_cue["pass_id"],weak_cue["start_ms"])
                            if len(weak_sent)<64 and weak_id not in weak_sent:
                                weak_patch=accent_bulk(payload,weak_room)
                        if weak_patch is not None:
                            if primary_patch is not None:meter.event("_primary_gate",ctx,reason="weak_priority")
                            additional_pixels=None;extra_mode=None;calibrated_count=0;pitch_patch=None;primary_patch=None
                        if (not silence_veto and bass_wave and pulse is not None
                                and pitch_room is not None and weak_patch is None and pitch_patch is None
                                and primary_patch is None and not calibrated_count and not speed and not active_gradient
                                and (last_bass_ack is None or time.monotonic()-last_bass_ack>=.95)):
                            wave_base=additional_pixels if additional_pixels is not None else payload
                            wave_patch=bass_patch(wave_base,features,pulse,ctx.get("position_s"),time.monotonic()-start,pitch_room)
                            if wave_patch is not None and not bass_sent.may_send((track,pulse.onset,wave_patch.stage)):
                                wave_patch=None
                            if wave_patch is not None:
                                # No additional packet; honor the already
                                # approved deadline given the unchanged count.
                                if uniform_fill and decorative is not None and policy.deadline(
                                        features,start,time.monotonic(),len(runs(decorative)),recovery_fill)!="allow":
                                    wave_patch=None
                        if (not silence_veto and arrangement_loader is not None and dwell_patch is None and weak_patch is None and (wave_patch is None or optional_rank)
                                and pitch_patch is None and primary_patch is None and not calibrated_count
                                and not speed and not active_gradient and not stop.is_set()
                                and (last_arrangement_ack is None or time.monotonic()-last_arrangement_ack>=1.15)):
                            name=ctx.get("track");pos=ctx.get("position_s")
                            _,plan=arrangement_loader.current(name,features.get("_arrangement_uid"))
                            cue=plan.at(pos,slot=True) if plan is not None else None
                            if cue is not None:
                                base=additional_pixels if additional_pixels is not None else payload
                                try:
                                    candidate=accent_existing(base,features,cue,position=pos,
                                                                age=time.monotonic()-start,room=pitch_room)
                                except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError):
                                    candidate=None  # a failed optional cue never interrupts the original sender
                                if candidate is not None and arrangement_sent.may_send((name,cue.kind,cue.evidence,candidate.stage)):
                                    if (not uniform_fill or decorative is None or
                                            policy.deadline(features,start,time.monotonic(),len(runs(decorative)),recovery_fill)=="allow"):
                                        arrangement_patch=candidate
                        if optional_rank and wave_patch is not None and arrangement_patch is not None:
                            from optional_rank_0220 import compare as rank_optional
                            try:
                                chosen,rank_reason=rank_optional(additional_pixels if additional_pixels is not None else payload,
                                    features,pulse,wave_patch,arrangement_patch,position=ctx.get("position_s"),
                                    age=time.monotonic()-start)
                            except (OSError,RuntimeError,ValueError,TypeError,AttributeError,KeyError):
                                chosen,rank_reason="wave","rank_unavailable"
                            if chosen=="arrangement":wave_patch=None
                            else:arrangement_patch=None
                            meter.event("optional_rank",ctx,reason=rank_reason,winner=chosen,eligible=2,
                                        scope="existing optional palette/geometry; no extra packet or physical proof")
                        if (policy or ctx.get("sync_anchor_epoch") is not None) and not current_frame(ctx,brightness): continue
                        if policy: wire_start=time.monotonic()
                        wire_pixels=(weak_patch.pixels if weak_patch else wave_patch.pixels if wave_patch is not None
                                     else arrangement_patch.pixels if arrangement_patch is not None
                                     else additional_pixels if additional_pixels is not None else payload)
                        actual_wire_pixels=wire_pixels
                        # Experimental color-only adaptation of an ALREADY
                        # approved existing optional packet. No new route,
                        # hold, timer, retry or lease. Leave original
                        # wire_pixels/key/policy feedback unchanged.
                        if same_wire_runtime is not None:
                            if silence_veto or speed or active_gradient:same_wire_runtime.note("outer_silence_or_native")
                            elif spatial_lease is not None or dwell_patch is not None:same_wire_runtime.note("lease_owned")
                            elif weak_patch is not None:same_wire_runtime.note("weak_percussion_owned")
                        if (same_wire_runtime is not None and not silence_veto and not speed
                                and not active_gradient and spatial_lease is None and dwell_patch is None
                                and weak_patch is None):
                            family=("bass_wave" if wave_patch is not None else
                                    "arrangement" if arrangement_patch is not None else
                                    "primary" if not uniform_fill and decorative is None and primary_patch is not None
                                         and wire_pixels is additional_pixels else
                                    "instrument" if not uniform_fill and decorative is None and pitch_patch is not None
                                         and wire_pixels is additional_pixels else
                                    "additional" if not uniform_fill and decorative is None and extra_mode
                                         and wire_pixels is additional_pixels else None)
                            # Only at an already selected old ordinary spatial
                            # lease origin. Never change logical wire_pixels,
                            # seed state, continuation, cadence or later return.
                            width_args=None
                            if (family is None and spatial_enabled and uniform_fill and decorative is not None
                                    and not wire_restore and not native_beta and native_session is None
                                    and quiet_native is None and held_spatial is None and not unavailable
                                    and not any((wave_patch,arrangement_patch,pitch_patch,primary_patch))
                                    and pulse is None and fade is None and not smooth_now):
                                family="lease_origin_width"
                                fill_hint=policy.lanes.get("fill")
                                fill_hint=fill_hint.budget(time.monotonic()) if fill_hint is not None and fill_hint.until is None else None
                                if fill_hint is None:fill_hint=recovery_fill
                                width_args=dict(transport=ctx.get("width_transport"),sparse=ctx.get("width_sparse"),fill_hint=fill_hint)
                            if family is None:
                                same_wire_runtime.note("lease_seed_additional" if extra_mode and (uniform_fill or decorative is not None) else "not_approved_existing_optional")
                            if family is not None:
                                try:
                                    with self._lock:
                                        opts=self._state["settings"]
                                        provenance=(opts.get("same_wire_creative") is True
                                            and ctx.get("same_wire_settings_sha")==creative_digest(opts))
                                    if not provenance:same_wire_runtime.note("stale_settings")
                                    if provenance:
                                        binding=CreativeIdentity(ctx.get("track"),ctx.get("map_uid"),ctx.get("map_epoch"),
                                            ctx.get("same_wire_settings_sha"),brightness,ctx.get("frame_id"),
                                            ctx.get("position_s"),ctx.get("generation_s"))
                                        old_lane=policy.lanes.get(packet_bin(len(runs(wire_pixels))))
                                        old_budget=old_lane.budget(time.monotonic()) if old_lane is not None and old_lane.until is None else None
                                        creative_prediction,_=same_wire_runtime.propose(binding,features,wire_pixels,
                                            family=family,lane_budget=old_budget,now=time.monotonic(),event_epoch=ctx.get("cue_ledger_epoch"),
                                            width_args=width_args)
                                        if creative_prediction is not None:
                                            if not current_frame(ctx,brightness):
                                                same_wire_runtime.note("stale_frame");continue
                                            with self._lock:
                                                still_same=(self._state["settings"].get("same_wire_creative") is True and
                                                    creative_digest(self._state["settings"])==binding.settings_sha)
                                            recheck=recheck_width if family=="lease_origin_width" else recheck_multicolor
                                            if still_same and recheck(creative_prediction,binding,features,
                                                    lane_budget=old_budget,now=time.monotonic()):
                                                creative_wire=creative_prediction.adaptation.pixels
                                                actual_wire_pixels=creative_wire
                                            else:
                                                same_wire_runtime.note("stale_settings" if not still_same else "multicolor_deadline_recheck")
                                                creative_prediction=None
                                except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError,ImportError):
                                    same_wire_runtime.note("adapter_error")
                                    creative_prediction=None;creative_wire=None;actual_wire_pixels=wire_pixels
                        if creative_prediction is not None and policy:wire_start=time.monotonic()
                        ack_result=ObservedProxy(self.proxy,meter,ctx,brightness).api("diy_upload",pixels=actual_wire_pixels)
                        contract=getattr(type(self.proxy),"confirmed_transport_result",None)
                        cue_ack=(contract(self.proxy,"diy_upload",ack_result) if callable(contract) else
                                  ack_result is True or type(ack_result) is str and bool(ack_result))
                        if creative_prediction is not None:
                            try:
                                # Telemetry ACK must identify actual adapted
                                # bytes and exact source/epoch, not a preview.
                                last_ack=meter.last_ack or {}
                                creative_confirmed=(cue_ack and current_frame(ctx,brightness,after_ack=True)
                                    and last_ack.get("frame_id")==ctx.get("frame_id")
                                    and last_ack.get("map_uid")==ctx.get("map_uid")
                                    and last_ack.get("map_epoch")==ctx.get("map_epoch")
                                    and last_ack.get("route")=="bulk"
                                    and creative_digest(creative_expand(last_ack.get("rle")))==creative_prediction.adaptation.proposed_sha)
                                if creative_confirmed:
                                    same_wire_runtime.record_applied(ctx,creative_prediction,last_ack["ack_s"],True)
                                else:
                                    same_wire_runtime.note("ack_unconfirmed");creative_wire=None
                            except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError):
                                same_wire_runtime.note("ack_unconfirmed");creative_wire=None
                        cue_ack=cue_ack and current_frame(ctx,brightness,after_ack=True) if (arrangement_patch or wave_patch or primary_patch) else False
                        if spatial_enabled:
                            ack_now=time.monotonic()
                            # A count/shape contract is rechecked on the actual acknowledged payload,
                            # not on the calculated UI image or on the pre-overlay baseline.
                            if dwell_patch is not None and wire_pixels is dwell_patch and current_frame(ctx,brightness,after_ack=True):
                                actual_shape=dwell_shape(wire_pixels)
                                detail=actual_shape.public()|dict(from_ack_s=spatial_lease.opened,
                                     elapsed_ms=round((ack_now-spatial_lease.opened)*1000),
                                     continuation=spatial_lease.continuations+1,baseline_rgb=fill_color)
                                next_lease=spatial_lease.advanced(wire_pixels,ack_now)
                                if next_lease is not None:spatial_lease=next_lease
                                meter.event("spatial_dwell_ack",ctx,spatial=detail)
                                features["spatial_dwell_ack"]=detail
                                if next_lease is None:spatial_done(ctx,"deadline_elapsed")
                            else:
                                if spatial_lease is not None and (dwell_shape(wire_pixels)!=spatial_lease.shape or mandatory_cue(features)):
                                    spatial_done(ctx,"protected" if mandatory_cue(features) else "ordinary_bulk")
                                if (uniform_fill and decorative is not None and spatial_lease is None and dwell_patch is None
                                        and not any((weak_patch,wave_patch,arrangement_patch,pitch_patch,primary_patch))
                                        and current_frame(ctx,brightness,after_ack=True)):
                                    fill_hint=policy.lane("fill").budget(ack_now)
                                    if fill_hint is None:fill_hint=recovery_fill
                                    spatial_lease=Lease.seed(wire_pixels,features,(token,brightness),start,ack_now,fill_hint)
                                    if spatial_lease is not None:
                                        meter.event("spatial_dwell_start",ctx,spatial=spatial_lease.shape.public()|
                                            dict(from_ack_s=ack_now,until_s=spatial_lease.until))
                                    if creative_prediction is not None and creative_prediction.old_family=="lease_origin_width" and creative_wire is not None:
                                        same_wire_runtime.confirm_width_seed(ctx,spatial_lease,ack_now)
                                        meter.event("same_wire_width_seed_ack",ctx,
                                            actual_seed=spatial_lease is not None,
                                            original_logical_sha=creative_digest(tuple(wire_pixels)),
                                            actual_wire_sha=creative_prediction.adaptation.proposed_sha,
                                            old_lease_cap_s=(spatial_lease.until-ack_now if spatial_lease is not None else None),
                                            extra_sends=0,physical_visibility_confirmed=False)
                        if arrangement_patch is not None and cue_ack:
                            last_arrangement_ack=time.monotonic()
                            arrangement_sent.add((ctx.get("track"),arrangement_patch.cue.kind,
                                                  arrangement_patch.cue.evidence,arrangement_patch.stage))
                            detail=arrangement_patch.public()
                            features["arrangement_ack"]=detail
                            meter.event("arrangement_ack",ctx,arrangement=detail)
                        if wave_patch is not None and cue_ack:
                            bass_sent.add((track,pulse.onset,wave_patch.stage))
                            last_bass_ack=time.monotonic()
                            details=dict(onset=pulse.onset,stage=wave_patch.stage,boundary=wave_patch.boundary,
                                         offset=wave_patch.offset,tones=wave_patch.tones,palette=wave_patch.palette)
                            features["bass_wave_ack"]=details
                            meter.event("bass_wave_ack",ctx,bass_wave=details)
                        if extra_mode:
                            features["additional_effect_ack"]=extra_mode
                            meter.event("additional_effect_ack",ctx,effect=extra_mode)
                            if calibrated_count:
                                features["calibrated_palette_ack"]=calibrated_count
                                meter.event("calibrated_palette_ack",ctx,leds=calibrated_count)
                        if pitch_patch is not None:
                            pitch_sent.add(pitch_patch.key)
                            features["instrument_reaction_ack"]=pitch_patch.details
                            meter.event("instrument_reaction_ack",ctx,instrument_cue=pitch_patch.details)
                        if primary_patch is not None and cue_ack:
                            last_primary_ack=time.monotonic()
                            primary_sent.add(primary_patch.key)
                            features["primary_reaction_ack"]=primary_patch.details
                            meter.event("primary_reaction_ack",ctx,instrument_cue=primary_patch.details)
                        if weak_patch:
                            weak_sent.add(weak_id)
                            details=dict(start_ms=weak_cue["start_ms"],led_from=weak_patch.a,
                                         led_to=weak_patch.b,from_rgb=weak_patch.before,
                                         to_rgb=weak_patch.after)
                            features["weak_percussion_ack"]=details
                            meter.event("weak_percussion_ack",ctx,**details)
                    active_gradient = None
                    quiet_native=None
                    if (policy or ctx.get("sync_anchor_epoch") is not None) and not current_frame(ctx,brightness,after_ack=True):
                        # The command was acknowledged physically, but belongs
                        # to a cancelled epoch. Preserve only physical dwell;
                        # do not train lead estimates or carry a cue/lease/UI
                        # into the new track/seek. New epoch reacquires state.
                        if policy:policy.ack(token,key)
                        last=None;last_visual=None;held_spatial=None;last_plain_fill=None
                        spatial_done(ctx,"stale_ack")
                        next_send=max(next_send,sent_at+FRAME_INTERVAL)
                        continue
                    duration = time.monotonic() - sent_at
                    if policy:
                        at=time.monotonic()
                        policy.ack(token,key)
                        last_applied_brightness=brightness
                        direct=uniform_fill and decorative is None
                        count=1 if direct else len(runs(payload))
                        lane=policy.lane("fill" if direct else packet_bin(count))
                        wire_duration=at-wire_start
                        old=lane.budget(wire_start)
                        optional=uniform_fill and decorative is not None
                        lane.observe(at,wire_duration,ordinary=not optional)
                        if optional and ((old is not None and wire_duration>old+.04)
                                         or wire_duration>(.40 if packet_bin(count)==1 else 1.2)):
                            lane.backoff(at)
                            meter.event("scheduler_backoff",ctx,reason="slow_ack",runs=count,
                                        duration_s=wire_duration,previous_budget_s=old,retry_after_s=lane.until-at)
                        # All legitimate small original uploads contribute recovery evidence; no trial writes.
                        if not optional and not direct and packet_bin(count)==1:
                            recovery_bulk=lane.budget(at)
                    if not policy and recovery_conversion and recovery_bulk is not None and duration>recovery_bulk+.04:
                        recovery_allowed=False
                    if uniform_fill and decorative is None:
                        recovery_fill = max(duration,recovery_fill*.97) if recovery_fill is not None else duration
                    if (not uniform_fill or decorative is not None) and len(runs(decorative if decorative is not None else expand(zones)))<=14:
                        now=time.monotonic()
                        if compact_sample_at is not None and now-compact_sample_at>120.:
                            compact_samples.clear()
                        compact_samples.append(duration)
                        compact_sample_at=now
                    if uniform_fill and decorative is not None:
                        # Lead estimates describe original fill or bulk, not
                        # the optional conversion on this single accepted tick.
                        if dwell_patch is None:last_decorative_end = sent_at + duration
                        if len(runs(decorative))<=12:
                            now=time.monotonic()
                            remaining=max(0.,features.get("next_kick",0)/100-(now-start)-.12)
                            held_spatial=(zones[0],now+min(.32,remaining))
                            recovery_bulk=max(duration,recovery_bulk*.97) if recovery_bulk is not None else duration
                            last_bulk = duration
                            last_bulk_at = time.monotonic()
                        if not policy and duration > (.40 if len(runs(decorative))<=12 else 1.2):
                            decorative_bulk_allowed = False
                    else:
                        held_spatial=None
                        if not uniform_fill:
                            count=len(runs(expand(zones)))
                            if count<=14:
                                last_bulk = duration
                                last_bulk_at = time.monotonic()
                            elif large_bulk is None or count>=large_bulk[0]:
                                large_bulk=(count,duration,time.monotonic())
                        if stride>1:
                            sparse_transport = duration if not sparse_transport else .7*sparse_transport+.3*duration
                        elif "ai_trail" not in features and "ai_fifth" not in features:
                            transport = duration if not transport else transport * .8 + duration * .2
                if not self.proxy:
                    meter.event("preview",ctx)
                end = time.monotonic()
                last = zones
                # The BLE transfer already occupies most of a frame period.
                # Never stack another full interval on top of that work.
                # Speed up colour and recovery frames only. Retain the full
                # dwell on scheduled impacts and on multi-packet uploads.
                fast_fill = (features.get("ai_expressive") and stride==1
                             and features["kick_age"]>=16 and len(set(zones))==1)
                next_send = sent_at + (.10 if fast_fill else FRAME_INTERVAL)
                shown = (list(decorative) if decorative is not None else [fill_color]*len(zones) if fill_color else zones)
                last_visual=tuple(expand(shown))  # Original chosen payload, never weak decoration.
                if weak_patch:
                    shown=list(weak_patch.pixels)
                elif wave_patch is not None:
                    shown=list(wave_patch.pixels)
                elif arrangement_patch is not None:
                    shown=list(arrangement_patch.pixels)
                elif additional_pixels is not None:
                    shown=list(additional_pixels)
                if creative_wire is not None:
                    shown=list(creative_wire)  # actual acknowledged pixels, not baseline key
                if (policy or ctx.get("sync_anchor_epoch") is not None) and self.proxy and not current_frame(ctx,brightness,after_ack=True):
                    # The in-flight commit really reached the proxy, but it is not current-map state.
                    continue
                ack_6s={}
                if features.get("spatial_dwell_ack"):
                    ack_6s["spatial_dwell_last"]=features["spatial_dwell_ack"]|{"track":ctx.get("track"),"position_s":ctx.get("position_s")}
                if features.get("primary_reaction_ack") is not None:
                    ack_6s["primary_reaction_last"]=(primary_patch.details|
                        {"track":ctx.get("track"),"position_s":ctx.get("position_s")})
                if features.get("bass_wave_ack") is not None:
                    ack_6s["envelope_reaction_last"]={"kind":"bass","track":ctx.get("track"),
                        "position_s":ctx.get("position_s"),"offset":wave_patch.offset}
                if features.get("arrangement_ack") is not None:
                    ack_6s["arrangement_reaction_last"]=arrangement_patch.public()|{
                        "track":ctx.get("track"),"position_s":ctx.get("position_s")}
                self.update(features=features, zones=shown, zones_kind="actual" if self.proxy else "preview", color=shown[0][1:],
                            latency=round((end - start) * 1000) if self.proxy else None,**ack_6s)
        finally:
            spatial_done(ctx,"session_end")
            stop.set()
            worker.join(timeout=2)
            if primary_loader is not None:primary_loader.close()
            if envelope_loader is not None:envelope_loader.close()
            if arrangement_loader is not None:arrangement_loader.close()
            if silence_loader is not None:silence_loader.close()
            if same_wire_runtime is not None:
                meter.same_wire_tracker=None
                try:same_wire_runtime.close()
                except (OSError,RuntimeError,ValueError,TypeError,KeyError,AttributeError):pass
            if plan_worker is not None:plan_worker.close()
            if strict_worker is not None:strict_worker.close()
            # Unlike a static DIY drawing, a real onboard effect runs after Q.
            if active_gradient and quiet_native is None and self.proxy.api("status")==self.device:
                ObservedProxy(self.proxy,meter,ctx,active_gradient[1]).api("color",rgb="0000ff",brightness=active_gradient[1])
