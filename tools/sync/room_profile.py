"""Global beta-only spatial layout; never plays or alters a frame."""
from profile_paths import DATA_HOME
import json
import os
from pathlib import Path
import stat
import tempfile
import threading

from music_visuals import LEDS

PROFILE = DATA_HOME/'room-profile.json'
SCHEMA = 1
MAX_FILE = 2048
ROLES = ("desk", "room", "ceiling")


def validate(boundaries, led_count):
    if (type(boundaries) not in (list, tuple) or len(boundaries) != 2
            or any(type(n) is not int for n in boundaries)):
        raise ValueError("Нужны два целых номера границ")
    a, b = boundaries
    if not 0 < a < b < led_count:
        raise ValueError("Границы должны идти по порядку и оставлять хотя бы один LED каждой зоне")
    return a, b


def calibration_sample(boundaries, led_count):
    """One static A/B/A marker image; same mixed codes used for transport measurement."""
    a, b = validate(boundaries, led_count)
    first, second = "#010201", "#010102"
    runs = [[a, first], [b-a, second], [led_count-b, first]]
    return runs, [rgb for length, rgb in runs for _ in range(length)]


class RoomProfile:
    def __init__(self, path=PROFILE, led_count=LEDS):
        if type(led_count) is not int or not 3 <= led_count <= 400:
            raise ValueError("Профиль поддерживает 3–400 LED")
        self.path = Path(path) if path is not None else None
        self.led_count = led_count
        self.defaults = (led_count // 3, (2 * led_count) // 3)
        self._lock = threading.Lock()
        self._boundaries = self.defaults
        self._approximate = True
        self._warning = ""
        self._load()

    def _load(self):
        if self.path is None:
            return
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as handle:
                metadata = os.fstat(handle.fileno())
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_FILE:
                    raise ValueError("Некорректный файл профиля")
                raw = handle.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE:
                raise ValueError("Профиль слишком большой")
            data = json.loads(raw)
            if (type(data) is not dict or set(data) != {"schema", "led_count", "boundaries", "approximate"}
                    or type(data["schema"]) is not int or data["schema"] != SCHEMA
                    or type(data["led_count"]) is not int or data["led_count"] != self.led_count
                    or type(data["approximate"]) is not bool):
                raise ValueError("Профиль не соответствует длине ленты")
            boundaries = validate(data["boundaries"], self.led_count)
            if data["approximate"] and boundaries != self.defaults:
                raise ValueError("Приблизительный профиль должен быть разделён на трети")
            self._boundaries, self._approximate = boundaries, data["approximate"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError):
            self._warning = "Сохранённый профиль не прочитался или относится к другой длине. Показаны примерные трети."

    def _payload(self, bounds, approximate):
        return dict(schema=SCHEMA, led_count=self.led_count, boundaries=list(bounds), approximate=approximate)

    def _snapshot(self):
        a, b = self._boundaries
        return self._payload(self._boundaries, self._approximate) | {
            "counts": dict(zip(ROLES, (a, b - a, self.led_count - b))),
            "warning": self._warning,
        }

    def snapshot(self):
        with self._lock:
            return self._snapshot()

    def _store(self, bounds, approximate):
        if self.path is not None:
            parent = self.path.parent
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if parent.is_symlink():
                raise OSError("Папка профиля карты не должна быть ссылкой")
            temp = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=parent,
                                                 prefix=".room-profile-", delete=False) as handle:
                    temp = handle.name
                    json.dump(self._payload(bounds, approximate), handle, separators=(",", ":"))
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
                temp = None
            finally:
                if temp is not None:
                    try:
                        os.unlink(temp)
                    except FileNotFoundError:
                        pass
        self._boundaries, self._approximate, self._warning = bounds, approximate, ""
        return self._snapshot()

    def set(self, boundaries):
        bounds = validate(boundaries, self.led_count)
        with self._lock:
            return self._store(bounds, False)

    def reset(self):
        with self._lock:
            return self._store(self.defaults, True)


def inherit_previous_layout(path=PROFILE, previous_path=None):
    """One-way import of validated user layout if new profile not yet saved."""
    target = RoomProfile(path)
    if previous_path is None or target.path.exists() or target.path.is_symlink():
        return target
    previous = RoomProfile(previous_path)
    data = previous.snapshot()
    if data["warning"] or data["approximate"]:
        return target
    # Never modify the user's previous version. Persist independent copy.
    try:
        target.set(data["boundaries"])
    except OSError:
        pass
    return target
