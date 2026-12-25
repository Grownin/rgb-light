"""Manual static controller timings; never imported by the music scheduler."""
from profile_paths import DATA_HOME
from itertools import groupby
import json
import math
import os
from pathlib import Path
from statistics import median
import stat
import tempfile
import time
from uuid import uuid4

SCHEMA = 1
SOURCE = "manual-static-controller-ack-v2"
PROFILE = DATA_HOME/'transport-manual.json'
LEDS = 200
CODES = ("#010201", "#010102")
RUNS = (2, 3, 6, 12, 14, 15, 28)
HOLD_S = 1.25
MAX_GAP_S = 120.
MAX_AGE_S = 12 * 3600.
TARGET = 20
CAP = 96
MAX_BYTES = 512 * 1024
ORDER = ("fill", *(f"bulk:{n}" for n in RUNS), *(f"recovery:{n}" for n in RUNS))


def request(data):
    if type(data) is dict:
        op = data.get("op")
        if op in ("fill", "recover") and set(data) == {"op"}:
            return op, 1
        if op == "bulk" and set(data) == {"op", "runs"} and type(data["runs"]) is int and data["runs"] in RUNS:
            return op, data["runs"]
    raise ValueError("Выбери заливку, 2/3/6/12/14/15/28 зон или возврат после bulk")


def pattern(n, phase):
    colors = CODES if phase == 0 else CODES[::-1]
    pixels = [colors[(i * n // LEDS) % 2] for i in range(LEDS)]
    rle = [[sum(1 for _ in group), rgb] for rgb, group in groupby(pixels)]
    return pixels, rle


def sample(op, n, phase, previous=None):
    if op == "recover":
        if previous not in RUNS:
            raise ValueError("Нет предыдущего подтверждённого объёмного кадра")
        label, n = f"recovery:{previous}", 1
    elif op == "fill":
        label, n = "fill", 1
    else:
        label = f"bulk:{n}"
    pixels, rle = pattern(n, phase)
    bulk = n != 1
    return dict(key=label, route="bulk" if bulk else "fill", led_count=LEDS, runs=n,
                preceding_bulk_runs=previous if op == "recover" else None,
                bulk_packets=(n + 13) // 14 if bulk else None,
                brightness=None if bulk else 2, rle=rle), (
        ("diy_upload", {"pixels": pixels}) if bulk else
        ("diy_fill", {"leds": LEDS, "rgb": pixels[0][1:], "brightness": 2})
    )


def finite(value):
    return type(value) in (int, float) and -1e11 < value < 1e11 and math.isfinite(value)


def trustworthy(key, row, now):
    if type(row) is not dict or set(row) != {"at", "ack_s", "gap_s", "session"} or key not in ORDER:
        return False
    at, delta, gap, session = (row[k] for k in ("at", "ack_s", "gap_s", "session"))
    if not (finite(at) and finite(delta) and 0 <= now - at <= MAX_AGE_S and
            (.020 if key.startswith("bulk:") else .005) <= delta <= 8. and
            type(session) is str and 0 < len(session) <= 40):
        return False
    return (finite(gap) and HOLD_S <= gap <= MAX_GAP_S) if key.startswith("recovery:") else gap is None


def stats(values):
    ordered = sorted(values)
    return dict(p50_ms=round(median(ordered) * 1000, 1),
                p95_ms=round(ordered[math.ceil(.95 * len(ordered))-1] * 1000, 1),
                max_ms=round(ordered[-1] * 1000, 1))


class ManualTransport:
    def __init__(self, device, path=None):
        self.device, self.path = device, path
        self.session = uuid4().hex
        self.phase = 0
        self.last_bulk = None
        self.rows = {}
        self.warning = ""
        self.read_only = False
        self.load()

    def load(self):
        if self.path is None:
            return
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as f:
                info = os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                    raise ValueError("invalid file")
                payload = json.loads(f.read(MAX_BYTES + 1))
            if (type(payload) is not dict or payload.get("schema") != SCHEMA or
                    payload.get("source") != SOURCE or type(payload.get("rows")) is not dict):
                raise ValueError("invalid format")
            if payload.get("device") == self.device:
                now = time.time()
                self.rows = {key: [row for row in values[-CAP:] if trustworthy(key, row, now)]
                             for key, values in payload["rows"].items()
                             if key in ORDER and isinstance(values, list)}
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError):
            self.warning = "Журнал ручных замеров не прочитался. Файл не перезаписывается."
            self.read_only = True

    def save(self, now):
        if self.path is None or self.read_only:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.parent.is_symlink():
            raise OSError("Папка журнала — ссылка")
        tempfile_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, prefix=".transport-", delete=False) as f:
                tempfile_path = f.name
                json.dump({"schema": SCHEMA, "source": SOURCE, "device": self.device,
                           "rows": {key: [row for row in values if trustworthy(key, row, now)][-CAP:]
                                    for key, values in self.rows.items()}}, f, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tempfile_path, self.path)
            tempfile_path = None
        finally:
            if tempfile_path is not None:
                os.unlink(tempfile_path)

    def add(self, key, duration, gap, now):
        row = dict(at=now, ack_s=duration, gap_s=gap, session=self.session)
        if not trustworthy(key, row, now):
            return False
        items = [v for v in self.rows.get(key, []) if trustworthy(key, v, now)]
        self.rows[key] = (items + [row])[-CAP:]
        try:
            self.save(now)
        except OSError:
            self.warning = "ACK учтён только на этот запуск: не удалось записать журнал."
        return True

    def previous(self, at, shared_last):
        prev = self.last_bulk
        if prev is None or prev[1] != shared_last or not 0 <= at - prev[1] <= MAX_GAP_S:
            return None
        return prev

    def snapshot(self, now_mono, now_wall, shared_last=None):
        results = {}
        for key in ORDER:
            rows = [v for v in self.rows.get(key, []) if trustworthy(key, v, now_wall)]
            if not rows:
                continue
            recovery, _, raw = key.partition(":")
            n = int(raw) if raw else 1
            item = stats([v["ack_s"] for v in rows]) | dict(
                count=len(rows), sessions=len({v["session"] for v in rows}),
                age_s=round(now_wall-max(v["at"] for v in rows), 1),
                route="bulk" if recovery == "bulk" else "fill", runs=n if recovery == "bulk" else 1,
                bulk_packets=(n+13)//14 if recovery == "bulk" else None,
                preceding_bulk_runs=n if recovery == "recovery" else None)
            if recovery == "recovery":
                item["gap_from_bulk_ack"] = stats([v["gap_s"] for v in rows])
            results[key] = item
        prev = self.previous(now_mono, shared_last)
        return dict(schema=SCHEMA, source=SOURCE, target=TARGET, fresh_max_s=MAX_AGE_S,
                    min_hold_ms=round(HOLD_S*1000), recovery_after_runs=prev[0] if prev else None,
                    remaining_ms=max(0, math.ceil((shared_last+HOLD_S-now_mono)*1000)) if shared_last is not None else 0,
                    results=results, warning=self.warning)
