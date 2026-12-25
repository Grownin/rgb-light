"""Small fixed controller lab, independent of the live music sender."""
from profile_paths import DATA_HOME
import json
import math
import os
from pathlib import Path
import stat
import tempfile
from uuid import uuid4

from transport_manual import CODES, LEDS, HOLD_S

PROFILE = DATA_HOME/'controller-probes.json'
SCHEMA = 1
MAX_ROWS = 80
MAX_FILE = 128 * 1024
FRESH_S = 120.
STYLES = ("Однотонный (контроль)", "Бегущий участок", "Накопление точек", "Метеор",
          "Волна", "Разреженная дорожка", "Бегущая точка", "Сдвигающийся участок")
NATIVE_RGB = ("#040300", "#040003")
NATIVE_INPUT = ("866400", "860064")  # Glowmote scale(3%) -> exactly NATIVE_RGB
SPEED = 5


def validate(data):
    if type(data) is dict:
        op = data.get("op")
        if op in ("baseline", "deferred", "abort") and set(data) == {"op"}:
            return op, None
        if (op == "deferred_pattern" and set(data) == {"op","groups","baseline_seen"}
                and type(data["groups"]) is int and data["groups"] in (3,6,12)
                and data["baseline_seen"] is True):
            return op, data["groups"]
        if (op in ("accent_audition","accent_short_audition") and set(data)=={"op","cue_id","consent"}
                and data["consent"] is True and type(data["cue_id"]) is str
                and len(data["cue_id"])==32 and all(c in "0123456789abcdef" for c in data["cue_id"])):
            return op,data["cue_id"]
        if (op == "native_return" and set(data)=={"op","id","motion_seen"}
                and data["motion_seen"] is True and type(data["id"]) is str
                and len(data["id"])==32 and all(c in "0123456789abcdef" for c in data["id"])):
            return op, data["id"]
        if op == "native" and set(data) == {"op","style","motion_ok"}:
            style, consent = data["style"], data["motion_ok"]
            if (type(style) is int and 0 <= style < len(STYLES)
                    and type(consent) is bool and (style == 0 or consent)):
                return op, style
        if op == "pixel" and set(data) == {"op","slot"} and type(data["slot"]) is int and 0 <= data["slot"] <= 2:
            return op, data["slot"]
        if (op == "observe" and set(data) == {"op","id","observation"}
                and type(data["id"]) is str and len(data["id"]) == 32
                and data["observation"] in ("as_expected", "no_change", "other")):
            return op, data
    raise ValueError("Неверная проба. 8/9, пользовательские RGB и команды не разрешены.")


def geometry(profile):
    bounds = profile.get("boundaries")
    if (profile.get("led_count") != LEDS or profile.get("approximate", True) or profile.get("warning")
            or type(bounds) not in (list,tuple) or len(bounds) != 2
            or any(type(n) is not int for n in bounds) or not 0 < bounds[0] < bounds[1] < LEDS):
        return None
    return tuple(bounds)


def targets(bounds):
    # Last three LEDs of the desk route if present, otherwise the center marker.
    start = bounds[0]-3 if bounds[0] >= 3 else 95
    return range(start, start+3)


def payload(op, n, bounds):
    if op == "baseline":
        rle = [[100,CODES[0]],[100,CODES[1]]]
        return "diy_upload", {"pixels": [rgb for length,rgb in rle for _ in range(length)]}, {
            "kind":"baseline","route":"diy_upload","runs":rle}
    if op == "native":
        return "effect", dict(mode=n,first=NATIVE_INPUT[0],second=NATIVE_INPUT[int(n != 0)],
                              speed=SPEED,brightness=3,reverse=False), {
            "kind":"native","route":"SGLS","style":n,"name":STYLES[n],"speed":SPEED,
            "input_brightness":3,"sent_rgb":[NATIVE_RGB[0],NATIVE_RGB[int(n != 0)]]}
    if op == "native_return" and type(n) is int and n in (1,7):
        return "native_return_probe", {"style":n}, {"kind":"native_return","route":"private_native_return",
            "style":n,"sent_rgb":[CODES[0]],"brightness":3}
    if op == "pixel":
        index = targets(bounds)[n]
        original = int(index >= 100)
        return "diy_pixel", dict(index=index,leds=LEDS,rgb=CODES[1-original][1:],brightness=2), {
            "kind":"pixel","route":"DOOD","slot":n,"index":index,"led":index+1,
            "baseline_rgb":CODES[original],"sent_rgb":[CODES[1-original]],"brightness":2}
    if op == "deferred":
        return "diy_deferred_probe", {}, {"kind":"deferred","route":"private_deferred","hold_requested_ms":2000}
    if op == "deferred_pattern" and type(n) is int and n in (3,6,12):
        return "diy_deferred_pattern_probe", {"groups":n}, {
            "kind":"deferred","route":"private_deferred","hold_requested_ms":2000,"groups":n}
    raise ValueError("Неверная проба")


class ProbeLab:
    def __init__(self, device, path=None):
        self.device, self.path = device, path
        self.history = []
        self.warning = ""
        self.write_blocked = False
        self.chain_ack = None
        self.chain_bounds = None
        self.pixel_slots = None
        self.active = None
        if self.path is not None:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as handle:
                    meta = os.fstat(handle.fileno())
                    if not stat.S_ISREG(meta.st_mode) or meta.st_size > MAX_FILE:
                        raise ValueError("invalid file")
                    record = json.loads(handle.read(MAX_FILE + 1))
                if (type(record) is not dict or record.get("schema") != SCHEMA
                        or type(record.get("rows")) is not list):
                    raise ValueError("invalid format")
                if record.get("device") == device:
                    self.history = [v for v in record["rows"][-MAX_ROWS:] if type(v) is dict]
            except FileNotFoundError:
                pass
            except (OSError,ValueError,TypeError):
                self.warning = "Журнал проб не прочитался; файл не будет перезаписан."
                self.write_blocked = True

    def save(self):
        if self.path is None or self.write_blocked:
            return
        temp = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.path.parent.is_symlink():
                raise OSError("profile is a symlink")
            with tempfile.NamedTemporaryFile(mode="w",dir=self.path.parent,prefix=".controller-probe-",delete=False) as f:
                temp=f.name
                json.dump(dict(schema=SCHEMA, device=self.device, rows=self.history), f,
                          ensure_ascii=False, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp,self.path)
            temp=None
        except (OSError,ValueError):
            self.warning = "Замер доступен в текущем окне, но не записался на диск."
        finally:
            if temp is not None:
                os.unlink(temp)

    def reset_chain(self):
        self.chain_ack = self.chain_bounds = self.pixel_slots = self.active = None

    def current(self, now, shared_ack, bounds):
        return (self.chain_ack is not None and self.chain_ack == shared_ack
                and self.chain_bounds == bounds and 0 <= now-self.chain_ack <= FRESH_S)

    def usable(self, now, shared_ack, bounds):
        # Preserve the result for an explicit visual observation, but the
        # previous baseline is consumed by each attempted deferred probe.
        return self.current(now,shared_ack,bounds) and self.active is not None and self.active["kind"] not in ("deferred","native_return","accent_audition","accent_short_audition")

    def return_ready(self, now, shared_ack, bounds):
        return (self.usable(now,shared_ack,bounds) and self.active["kind"]=="native"
                and self.active.get("style") in (1,7) and self.active.get("return_ready") is True)

    def confirmed(self, descriptor, *, duration, after, wall, bounds, pixels):
        self.chain_ack, self.chain_bounds = after, bounds
        self.pixel_slots = pixels
        timing = {"request_ms":round(duration*1000,1)} if descriptor["kind"] in ("deferred","native_return","accent_audition","accent_short_audition") else {
            "ack_ms":round(duration*1000,1)}
        event = descriptor | timing | {"id":uuid4().hex,"at":wall,"observation":None}
        self.active = event
        self.history = (self.history+[event])[-MAX_ROWS:]
        self.save()
        return event

    def observe(self, data):
        row = self.active
        if row is None or row["id"] != data["id"]:
            raise ValueError("Эта проба больше не активна.")
        row["observation"] = data["observation"]
        self.save()
        return row

    def snapshot(self, now, shared_ack, bounds, preview, idle):
        current = self.current(now,shared_ack,bounds)
        usable = self.usable(now,shared_ack,bounds)
        free = self.pixel_slots if usable else None
        return dict(schema=SCHEMA, preview=preview, valid_map=bounds is not None,idle=idle,
                    supported=usable, history=self.history[-12:], warning=self.warning,
                    active=self.active if current else None,
                    region=list(targets(bounds)) if bounds is not None else [],
                    at_desk_edge=bool(bounds and bounds[0]>=3),
                    # Deferred compares against a known unmodified baseline.
                    can_defer=bool(free is not None and len(free)==0),
                    can_native_return=bool(self.return_ready(now,shared_ack,bounds)),
                    pixel_available=[i for i in range(3) if free is not None and i not in free],
                    expires_in_ms=max(0,math.ceil((self.chain_ack+FRESH_S-now)*1000)) if current else 0,
                    wait_ms=max(0,math.ceil((shared_ack+HOLD_S-now)*1000)) if shared_ack is not None else 0)


class DeferredBridge:
    """Private preconfigured loopback bridge. Browser never supplies its capability."""
    def __init__(self, port, token):
        import re
        import threading
        if type(port) is not int or not 1 <= port <= 65535 or not re.fullmatch("[0-9a-f]{64}",token):
            raise ValueError("invalid private bridge configuration")
        self._port, self._token = port, token
        self._lock = threading.Lock()
        self._busy = False

    def _request(self, endpoint, timeout, body=None):
        from http.client import HTTPConnection
        from contextlib import closing
        with closing(HTTPConnection("127.0.0.1",self._port,timeout=timeout)) as conn:
            conn.request("POST", "/api/"+endpoint, b"{}" if body is None else json.dumps(body).encode(), {
                "Content-Type":"application/json", "X-Rgb-Probe":self._token})
            reply = conn.getresponse()
            data = json.loads(reply.read(16385))
            if reply.status!=200 or type(data) is not dict or "ok" not in data:
                raise RuntimeError("Приватная проба недоступна или была отклонена контроллером.")
            return data["ok"]

    def run(self, groups=None):
        if groups is not None and (type(groups) is not int or groups not in (3,6,12)):
            raise ValueError("Неверное количество зон.")
        with self._lock:
            if self._busy:
                raise RuntimeError("Приватная проба уже идёт.")
            self._busy=True
        try:
            if groups is None:
                return self._request("diy_deferred_probe",8)
            return self._request("diy_deferred_pattern_probe",8,{"groups":groups})
        finally:
            with self._lock:
                self._busy=False

    def accent_audition(self,dark,hold_ms):
        if type(dark) is not int or dark not in (0,1) or type(hold_ms) is not int or not 1250<=hold_ms<=1800:
            raise ValueError("Неверная ограниченная проба акцента.")
        with self._lock:
            if self._busy:raise RuntimeError("Приватная проба уже идёт.")
            self._busy=True
        try:
            return self._request("accent_audition",9,{"dark":dark,"hold_ms":hold_ms})
        finally:
            with self._lock:self._busy=False

    def accent_short_audition(self,dark):
        if type(dark) is not int or dark not in (0,1):
            raise ValueError("Неверная короткая проба.")
        with self._lock:
            if self._busy:raise RuntimeError("Приватная проба уже идёт.")
            self._busy=True
        try:
            return self._request("accent_short_audition",9,{"dark":dark})
        finally:
            with self._lock:self._busy=False

    def native_return(self, style):
        if type(style) is not int or style not in (1,7):
            raise ValueError("Только подтверждённый стиль 1 или 7.")
        return self._request("native_return_probe",5,{"style":style})

    def abort(self):
        with self._lock:
            if not self._busy:
                return False
            # No sync.actions lock needed; no other light state change permitted here.
            result=self._request("diy_deferred_abort",3)
            return type(result) is dict and result.get("outcome")=="abort_requested"


def short_calibration_row(device,rgb,path=PROFILE):
    """Only persisted visual confirmation of exact short test; latest matching
    trial wins, so repeating or rejecting a sample cannot keep stale approval.
    Never opens a controller and never writes the journal.
    """
    if rgb not in ("#000001","#000100") or not isinstance(device,str) or not device:
        return None
    lab=ProbeLab(device,path)
    if lab.write_blocked:return None
    for row in reversed(lab.history):
        if row.get("kind")!="accent_short_audition":continue
        a=row.get("audition")
        if not isinstance(a,dict):return None
        if a.get("requested_rgb")!=rgb:continue
        hold=a.get("hold_ms")
        marks=a.get("marks")
        labels=("native_request_start","native_ack","hold_end","enter_request_start","enter_write_done","fill_request_start","fill_ack")
        if type(marks) is not dict or set(marks)!=set(labels):return None
        values=[marks[k] for k in labels]
        if any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=7800 for v in values):return None
        if values!=sorted(values) or type(hold) not in (int,float) or abs(hold-round(marks["hold_end"]-marks["native_ack"],2))>.01:return None
        cue=row.get("cue")
        if not isinstance(cue,dict) or cue.get("expected_rgb")!=rgb:return None
        valid=(row.get("route")=="private_accent_short_audition"
                and row.get("observation")=="as_expected"
                and a.get("outcome")=="dark_fill_acknowledged" and a.get("actual_rgb")==rgb
                and type(a.get("style")) is int and a["style"]==1
                and type(a.get("brightness")) is int and a["brightness"]==3
                and type(a.get("leds")) is int and a["leds"]==200
                and type(a.get("hold_requested_ms")) is int and a["hold_requested_ms"]==500
                and type(hold) in (int,float) and 499<=hold<=650
                and a.get("native_ack")=="SGLS" and a.get("enter_ack") is False and a.get("fill_ack")=="DOOD")
        return row if valid else None
    return None

def short_calibration_ready(device,rgb,path=PROFILE):
    return short_calibration_row(device,rgb,path) is not None

def short_calibration_reserve(device,rgb,path=PROFILE):
    """Independent return reserve in ms from latest physically confirmed
    exact 500ms test. The one sample is not a distribution. Reserve includes
    selected modeled phase allowance 25ms + local write deadline 40ms +
    15ms additional host/radio tail allowance, rounded upward to 10ms.
    """
    row=short_calibration_row(device,rgb,path)
    if row is None:return None
    marks=row["audition"]["marks"]
    observed=marks["fill_ack"]-marks["fill_request_start"]
    if not 0<observed<=2600:return None
    return max(120,int(math.ceil((observed+25+40+15)/10)*10))


def accent_audition_ack(result,cue,*,short=False):
    expected=cue["expected_rgb"];hold=500 if short else cue["manual_hold_ms"]
    if expected not in ("#000001","#000100"):raise ValueError("Неверный исходный темный цвет.")
    labels=("native_request_start","native_ack","hold_end","enter_request_start","enter_write_done","fill_request_start","fill_ack")
    if (type(result) is not dict or set(result)!={"outcome","leds","brightness","style","requested_rgb","actual_rgb",
                "hold_ms","native_ack","enter_ack","fill_ack","marks"}
            or result["outcome"] not in ("dark_fill_acknowledged","cancelled_static_acknowledged")
            or result["leds"]!=200 or result["brightness"]!=3 or result["style"]!=1
            or result["hold_ms"]!=hold or result["requested_rgb"]!=expected or
                result["actual_rgb"]!=(expected if result["outcome"]=="dark_fill_acknowledged" else CODES[0])
            or result["native_ack"]!="SGLS" or result["enter_ack"] is not False or result["fill_ack"]!="DOOD"):
        raise RuntimeError("Проба акцента не подтверждена; состояние света неизвестно.")
    rows=result["marks"]
    if type(rows) is not list or len(rows)!=len(labels):
        raise RuntimeError("Неполный ответ пробы акцента.")
    marks={};last=-1
    for step,row in zip(labels,rows):
        if (type(row) is not dict or set(row)!={"step","ms"} or row["step"]!=step
                or type(row["ms"]) not in (int,float) or not max(0,last)<=row["ms"]<=7800):
            raise RuntimeError("Неверные отметки пробы акцента.")
        marks[step]=last=row["ms"]
    elapsed=round(marks["hold_end"]-marks["native_ack"],2)
    if elapsed<(499 if short else 1249) or (result["outcome"]=="dark_fill_acknowledged" and not hold-1<=elapsed<=hold+150):
        raise RuntimeError("Время пробной паузы не подтверждено.")
    return {"audition":dict(outcome=result["outcome"],requested_rgb=expected,actual_rgb=result["actual_rgb"],
        hold_requested_ms=hold,hold_ms=elapsed,brightness=3,leds=200,style=1,native_ack="SGLS",
        enter_ack=False,fill_ack="DOOD",marks=marks,native_ms=round(marks["native_ack"]-marks["native_request_start"],2),
        return_ms=round(marks["fill_ack"]-marks["enter_request_start"],2))}

def native_return_ack(result,style):
    labels=("enter_request_start","enter_write_done","fill_request_start","fill_ack")
    if (type(style) is not int or style not in (1,7) or type(result) is not dict
            or set(result)!={"outcome","style","leds","rgb","brightness","enter_ack","fill_ack","marks"}
            or result["outcome"]!="fill_acknowledged" or type(result["style"]) is not int
            or result["style"]!=style or result["leds"]!=200 or result["rgb"]!=CODES[0]
            or result["brightness"]!=3 or result["enter_ack"] is not False or result["fill_ack"]!="DOOD"):
        raise RuntimeError("Возврат не подтверждён. Состояние света неизвестно.")
    rows=result["marks"]
    if type(rows) is not list or len(rows)!=4:
        raise RuntimeError("Неполный ответ возврата.")
    marks={}
    last=-1
    for step,row in zip(labels,rows):
        if (type(row) is not dict or set(row)!={"step","ms"} or row["step"]!=step
                or type(row["ms"]) not in (int,float) or not max(0,last)<=row["ms"]<=2600):
            raise RuntimeError("Некорректные времена подтверждения возврата.")
        marks[step]=last=row["ms"]
    def elapsed(a,b):return round(marks[b]-marks[a],2)
    return {"native_return":dict(outcome="fill_acknowledged",style=style,rgb=CODES[0],brightness=3,leds=200,
              enter_ack=False,fill_ack="DOOD",marks=marks,
              enter_ms=elapsed(labels[0],labels[1]),fill_ms=elapsed(labels[2],labels[3]),
              total_ms=elapsed(labels[0],labels[3]))}

def deferred_ack(result, groups=2):
    """Bound and validate structured statistics, never report a reveal as acknowledged."""
    outcomes = ("reveal_written","cancelled","stage_failed","stage_timeout","reveal_unknown","cleanup_failed")
    stage=("header_send","header_ack","frame_send","frame_ack","close_send","close_ack")
    finish=("reveal_due","reveal_write_start","reveal_write_done")
    cleanup=("cleanup_close_send","cleanup_close_ack","discard_write_start","discard_write_done")
    if (type(result) is not dict or result.get("leds")!=200 or type(groups) is not int or groups not in (2,3,6,12)
            or type(result.get("runs")) is not int or result["runs"]!=groups
            or result.get("hold_ms")!=2000 or result.get("reveal_ack") is not False
            or result.get("outcome") not in outcomes or type(result.get("connection_retired")) is not bool):
        raise RuntimeError("Нет ожидаемого ответа staged/reveal.")
    rows=result.get("marks")
    if type(rows) is not list or len(rows)>20:
        raise RuntimeError("Некорректные отметки времени приватной пробы.")
    marks={}
    last=-1
    for row in rows:
        if (type(row) is not dict or row.get("step") not in stage+finish+cleanup or row["step"] in marks
                or type(row.get("ms")) not in (int,float) or not max(last,0)<=row["ms"]<=9000):
            raise RuntimeError("Некорректная отметка времени приватной пробы.")
        marks[row["step"]]=last=row["ms"]
    outcome=result["outcome"]
    if outcome=="reveal_written" and not all(k in marks for k in stage+finish):
        raise RuntimeError("Нет всех отметок завершённой отправки.")
    def span(start,end):
        return round(marks[end]-marks[start],2) if start in marks and end in marks and marks[end]>=marks[start] else None
    return {"deferred":dict(outcome=outcome, marks=marks, groups=groups, hold_requested_ms=2000,
                            stage_ms=span("header_send","close_ack"), pause_ms=span("close_ack","reveal_write_start"),
                            reveal_ms=span("reveal_write_start","reveal_write_done"), reveal_confirmed=False,
                            connection_retired=result["connection_retired"])}
