"""Serial, rate-limited updates through Glowmote's local HTTP API."""
import http.client
import json
import threading
import time
from collections import deque
from contextlib import closing

import sources
from music_engine import Analyzer, DT
from pilot_sync import Pilot
from neural_reactions import trail_pixels
from music_follow import AUTO, Follow
from music_visuals import (LEDS, LIMIT, DEFAULTS, CHOICES, Renderer, expand,
                           quantize, settings)

import os
DEVICE = os.environ.get("RGB_LIGHT_DEVICE", "ISP-ABC123")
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
    def __init__(self, port=8484):
        self.port = port

    def request(self, method, path, body=None, timeout=8):
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)) as conn:
            headers = {"Content-Type": "application/json"} if body is not None else {}
            conn.request(method, path, body, headers)
            res = conn.getresponse()
            return res.status, res.getheader("Content-Type", "application/octet-stream"), res.read()

    def api(self, endpoint, **params):
        status, _, raw = self.request("POST", "/api/" + endpoint, json.dumps(params),
                                      timeout=20 if endpoint in ("scan_lights", "connect") else 5)
        data = json.loads(raw)
        if status != 200 or not isinstance(data, dict) or "ok" not in data:
            message = data.get("error") if isinstance(data, dict) else None
            raise RuntimeError(message or f"Glowmote: HTTP {status}")
        return data["ok"]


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
        self.actions = threading.RLock()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._state = dict(mode="idle", brightness=2, color="000000", message="",
                           device=device, preview=proxy is None, limit=LIMIT,
                           settings=DEFAULTS.copy(), choices=CHOICES, zones=[], features={})
        self._next = False
        self._last_seen = time.monotonic()

    def update(self, **fields):
        with self._lock:
            self._state.update(fields)

    def state(self):
        with self._lock:
            self._last_seen = time.monotonic()
            return dict(self._state)

    def stop(self):
        with self.actions:
            self._stop.set()
            if self._thread:
                self._thread.join(timeout=7)
                if self._thread.is_alive():
                    raise RuntimeError("Ожидаю завершения предыдущей команды")
                self._thread = None
            self._next = False
            self.update(mode="idle", zones=[], features={}, latency=None, message="Синхронизация остановлена")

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
                        self._state["settings"] = settings(options, self._state["settings"])
                    self._state["brightness"] = brightness
                    if op == "next":
                        self._next = True
                if op != "music":
                    return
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
        # Keep analysing while the BLE transaction waits for its acknowledgments.
        # One replaceable frame only, so a slow adapter never builds a backlog.
        latest = deque(maxlen=1)
        errors = []
        ready = threading.Event()
        transport = sparse_transport = 0.

        def produce():
            analyzer, renderer = Analyzer(), Renderer()
            manual_pilot = Pilot()
            follow = None
            delay = deque(maxlen=16)
            graph = deque(maxlen=100)
            try:
                with closing(sources.live_audio(stop)) as stream:
                    for block in stream:
                        if stop.is_set():
                            break
                        start = time.monotonic()
                        with self._lock:
                            cfg = self._state["settings"]
                            manual, self._next = self._next, False
                            expired = start - self._last_seen > 12
                        if expired:
                            raise RuntimeError("Панель закрыта или не отвечает")
                        f = analyzer.process(block, .4 + .012 * cfg["sensitivity"])
                        pilot=manual_pilot
                        status=None
                        if cfg['pilot']==AUTO:
                            if follow is None:
                                follow=Follow()
                            current,status=follow.result
                            pilot=current or manual_pilot
                            cfg=cfg | {'pilot':current.name if current else DEFAULTS['pilot']}
                        elif follow:
                            follow.stop.set()
                            follow=None
                        pilot.apply(block, f, cfg, transport, sparse_transport)
                        if status and not f.get('mapped'):
                            f['pilot_status']=status+' · '+f.get('pilot_status','music')
                        frame, scene = renderer.render(f, cfg, manual, transport)
                        frame = pilot.paint(frame, f, cfg, scene)
                        if manual and cfg["mode"] == "Фиксированная сцена":
                            with self._lock:
                                if self._state["settings"] is cfg:
                                    self._state["settings"] = cfg | {"scene": scene}
                        f.update(renderer.rhythm.info)
                        f.update(scene=scene, compute=round((time.monotonic() - start)*1000, 2))
                        graph.append([round(x, 2) for x in (*f["bands"], f["flux"], f["envelope"])])
                        delay.append((start, frame, f | {"graph": list(graph)}))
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
                                        latest.append(item)
                                ready.set()
            except Exception as exc:
                errors.append(exc)
            finally:
                if follow:
                    follow.stop.set()
                ready.set()

        worker = threading.Thread(target=produce, daemon=True)
        worker.start()
        last, next_send = None, 0.
        active_gradient = None
        unavailable = False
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
                    start, frame, features = latest.pop()
                    brightness = self._state["brightness"]
                zones = [quantize(rgb, brightness) for rgb in frame]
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
                speed = features.get("native_gradient")
                variant = features.get("gradient_variant",0)
                if self.proxy and speed and not unavailable:
                    if active_gradient != (speed,brightness,variant):
                        if self.proxy.api("status") != self.device:
                            raise RuntimeError("Потеряно соединение с гирляндой")
                        if stop.is_set():
                            break
                        if active_gradient is None:
                            self.proxy.api("diy",on=False,keep=True)
                        last = None
                        try:
                            native_gradient(self.proxy,brightness,speed,variant)
                            active_gradient = (speed,brightness,variant)
                        except RuntimeError:
                            # A rejected scene falls back to the software intro.
                            unavailable = True
                    if not unavailable:
                        features["pilot_status"] += " · Градиент 4C"
                        self.update(features=features,zones=zones,color=zones[0][1:],latency=None)
                        continue
                if speed and unavailable:
                    features["pilot_status"] += " · Программный градиент"
                # Leave a transmission slot free for the next low note.
                if features.get("reserve_bass") and last is not None:
                    self.update(features=features)
                    continue
                if zones == last:
                    self.update(features=features)
                    continue
                sent_at = time.monotonic()
                if self.proxy:
                    if self.proxy.api("status") != self.device:
                        raise RuntimeError("Потеряно соединение с гирляндой")
                    if stop.is_set():
                        break
                    if last is None:
                        self.proxy.api("diy", on=True, keep=True)
                    if stop.is_set():
                        break
                    sent_at = time.monotonic()
                    if features.get("direct_fill") and len(set(zones))==1:
                        self.proxy.api("diy_fill",leds=LEDS,rgb=zones[0][1:],brightness=brightness)
                    else:
                        self.proxy.api("diy_upload", pixels=expand(zones))
                    active_gradient = None
                    duration = time.monotonic() - sent_at
                    if stride>1:
                        sparse_transport = duration if not sparse_transport else .7*sparse_transport+.3*duration
                    elif "ai_trail" not in features and "ai_fifth" not in features:
                        transport = duration if not transport else transport * .8 + duration * .2
                end = time.monotonic()
                last = zones
                # The BLE transfer already occupies most of a frame period.
                # Never stack another full interval on top of that work.
                # Speed up colour and recovery frames only. Retain the full
                # dwell on scheduled impacts and on multi-packet uploads.
                fast_fill = (features.get("ai_expressive") and stride==1
                             and features["kick_age"]>=16 and len(set(zones))==1)
                next_send = sent_at + (.10 if fast_fill else FRAME_INTERVAL)
                self.update(features=features, zones=zones, color=zones[0][1:],
                            latency=round((end - start) * 1000) if self.proxy else None)
        finally:
            stop.set()
            worker.join(timeout=2)
            # Unlike a static DIY drawing, an onboard effect runs after Q.
            if active_gradient and self.proxy.api("status")==self.device:
                self.proxy.api("color",rgb="0000ff",brightness=active_gradient[1])
