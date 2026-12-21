#!/usr/bin/python3 -B
"""One local FLAC, native stereo output and a playback clock for RGB Light."""
import argparse
import ctypes as c
import fcntl
import http.client
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import termios
import time
import tty

from pilot_analyze import atomic
from pilot_forms import ROOT,NAMES
import neural_map
from pilot_sync import LIVE,CLOCK,load_track

RATE = 44100
BPS = RATE*4
BLOCK = BPS//50
HERE = Path(__file__).resolve().parent


class Spec(c.Structure):
    _fields_ = [("format",c.c_int),("rate",c.c_uint32),("channels",c.c_uint8)]


class Buffer(c.Structure):
    _fields_ = [(k,c.c_uint32) for k in ("maxlength","tlength","prebuf","minreq","fragsize")]


class Output:
    """PulseAudio simple API, served by PipeWire on CachyOS."""
    def __init__(self):
        lib = self.lib = c.CDLL("libpulse-simple.so.0")
        ptr,string,num = c.c_void_p,c.c_char_p,c.c_int
        lib.pa_simple_new.restype = ptr
        lib.pa_simple_new.argtypes = [string,string,num,string,string,ptr,ptr,ptr,ptr]
        lib.pa_simple_write.argtypes = [ptr,ptr,c.c_size_t,ptr]
        lib.pa_simple_get_latency.argtypes = [ptr,ptr]
        lib.pa_simple_get_latency.restype = c.c_uint64
        lib.pa_simple_flush.argtypes = lib.pa_simple_drain.argtypes = [ptr,ptr]
        lib.pa_simple_free.argtypes = [ptr]
        lib.pa_simple_free.restype = None
        self.stream = lib.pa_simple_new(None,b"RGB Light Pilot",1,None,b"FLAC",
            c.byref(Spec(3,RATE,2)),None,c.byref(Buffer(-1,4*BLOCK,-1,BLOCK,-1)),None)
        if not self.stream:
            raise RuntimeError("Нет связи с аудиовыходом PipeWire")

    def write(self,data):
        if self.lib.pa_simple_write(self.stream,data,len(data),None)<0:
            raise RuntimeError("Прерван вывод звука")
        delay = self.lib.pa_simple_get_latency(self.stream,None)
        if delay>5000000:
            raise RuntimeError("Нет надёжной позиции аудиовыхода")
        return delay/1000000

    def flush(self):
        self.lib.pa_simple_flush(self.stream,None)

    def close(self):
        self.lib.pa_simple_free(self.stream)


def request(action=None):
    conn = http.client.HTTPConnection("127.0.0.1",8485,timeout=45)
    try:
        headers = {"X-Sync":"1","Origin":"http://127.0.0.1:8485","Content-Type":"application/json"}
        if action is None:
            conn.request("GET","/__sync/state",headers=headers)
        else:
            conn.request("POST","/__sync/action",json.dumps(action),headers)
        reply = conn.getresponse()
        data = json.loads(reply.read())
        if reply.status!=200:
            raise RuntimeError(data.get("error","RGB Light не отвечает"))
        return data
    finally:
        conn.close()


def ready():
    for i in range(120):
        try:
            state = request()
            if "pilot" not in state.get("settings",{}):
                raise RuntimeError("Полностью закрой RGB Light старой версии и запусти тест снова.")
            if state.get("preview"):
                raise RuntimeError("Закрой предпросмотр RGB Light и запусти тест снова.")
            return state
        except ConnectionRefusedError:
            if i==0:
                subprocess.Popen([str(HERE/"desktop/launch.py")],start_new_session=True,
                                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            time.sleep(.12)
    raise RuntimeError("Не удалось запустить RGB Light")


def action(state,op,name):
    return request(dict(op=op,brightness=state["brightness"],settings={"pilot":name}))


def mark(name,mode,position):
    stamp = max(0,round(position))
    label = f"{name} · {'A' if mode==LIVE else 'C' if mode.startswith(neural_map.PREFIX) else 'B'} · {stamp//60}:{stamp%60:02d}"
    with (ROOT/"marks.txt").open("a",encoding="utf-8") as out:
        out.write(label+"\n")
    return label


def play(name,path,uid,start,live,start_ai=False):
    state = ready()
    old = state["settings"]["pilot"]
    ai=neural_map.PREFIX+name
    choices=state.get("choices",{}).get("pilot",())
    ai_ready=False
    if ai in choices:
        try:
            neural_map.load(load_track(name))
            ai_ready=True
        except (OSError,ValueError,KeyError,TypeError,IndexError,neural_map.zlib.error):
            pass
    if start_ai and not ai_ready:
        raise RuntimeError("Нет карты AI или открыта старая версия RGB Light. Закрой приложение и проверь карту.")
    prior={k:state["settings"][k] for k in ("mode","blink") if k in state["settings"]}
    mode = LIVE if live else ai if start_ai else name
    sound = Output()
    terminal = termios.tcgetattr(0)
    owner = False
    decoder = None
    try:
        if start_ai:
            state=request(dict(op="music",brightness=state["brightness"],
                               settings=dict(pilot=mode,mode="Авто",blink="Мягкий ритм")))
        else:
            state = action(state,"music",mode)
        owner = True
        tty.setcbreak(0)
        print(name,"\nПробел — пауза   ← → 10 с   A — Импакт   B — Legacy   C — AI   M — метка   Q — выход")
        if not ai_ready:
            print("C недоступен. Проверь карту AI и перезапусти RGB Light после обновления.")
        paused = False
        position = start
        last_check = 0
        while True:
            if time.monotonic()-last_check>.48:
                state = request()
                if state["mode"]!="music" or state["settings"]["pilot"] not in (LIVE,name,ai):
                    owner = False
                    print("\n",state["message"])
                    break
                mode = state["settings"]["pilot"]
                last_check = time.monotonic()
            if select.select([0],[],[],.06 if paused else 0)[0]:
                key = os.read(0,32).lower()
                if key in (b"q",b"\x1b",b"\x04",b""):
                    break
                if key in (b"m","ь".encode(),"Ь".encode()):
                    try:
                        print("\nМетка ·",mark(name,mode,position))
                    except OSError as err:
                        print("\nНе удалось записать метку",err)
                if key in (b"a",b"b") or (key==b"c" and ai_ready):
                    mode = {b"a":LIVE,b"b":name,b"c":ai}[key]
                    state = action(request(),"settings",mode)
                if key in (b" ",b"\x1b[d",b"\x1b[c"):
                    if decoder:
                        decoder.terminate()
                        decoder.stdout.close()
                        decoder.wait()
                        decoder = None
                    sound.flush()
                    CLOCK.unlink(missing_ok=True)
                    if key==b" ":
                        paused = not paused
                    else:
                        position = max(0,position+(10 if key.endswith(b"c") else -10))
                    print(f"\r{position:7.2f} с  {'Пауза' if paused else 'Пуск'}        ",end="",flush=True)
            if paused:
                continue
            if decoder is None:
                decoder = subprocess.Popen(["ffmpeg","-nostdin","-v","error","-ss",str(position),
                    "-protocol_whitelist","file","-i",str(path),"-map","0:a:0","-ac","2","-ar",str(RATE),
                    "-f","s16le","-"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                sent = position
            block = decoder.stdout.read(BLOCK)
            if not block:
                if decoder.wait():
                    raise RuntimeError("FFmpeg не смог декодировать FLAC")
                sound.lib.pa_simple_drain(sound.stream,None)
                break
            delay = sound.write(block)
            sent += len(block)/BPS
            position = max(0,sent-delay)
            atomic(CLOCK,json.dumps([uid,time.monotonic(),position]).encode())
            if round(sent*50)%5==0:
                print(f"\r{position:7.2f} с  {'A · Импакт' if mode==LIVE else 'C · AI' if mode==ai else 'B · Legacy'}    ",end="",flush=True)
    finally:
        termios.tcsetattr(0,termios.TCSADRAIN,terminal)
        CLOCK.unlink(missing_ok=True)
        sound.close()
        if decoder:
            decoder.terminate()
            decoder.stdout.close()
            decoder.wait()
        if owner:
            try:
                state = request()
                if state["mode"]=="music" and state["settings"]["pilot"] in (name,LIVE,ai):
                    request(dict(op="stop",brightness=state["brightness"]))
                    if start_ai:
                        request(dict(op="settings",brightness=state["brightness"],settings=prior|dict(pilot=old)))
                    else:
                        action(state,"settings",old)
            except (OSError,RuntimeError):
                pass
        print()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("number",type=int,choices=range(1,len(NAMES)+1))
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--ai",action="store_true")
    parser.add_argument("--start",type=float,default=0)
    parser.add_argument("--check",action="store_true")
    args = parser.parse_args()
    idx = args.number-1
    name = NAMES[idx]
    path = Path(json.loads((ROOT/"tracks.json").read_text())[idx])
    data = load_track(name)
    if not path.is_file() or name.lower() not in path.stem.lower():
        raise RuntimeError("Проверь путь к FLAC в tracks.json")
    if not 0<=args.start<data["duration_samples"]/8000:
        raise RuntimeError("Позиция вне трека")
    if args.check:
        if args.ai:
            neural_map.load(data)
        print(name,"AI OK" if args.ai else "OK")
        return
    with (ROOT/"player.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Сначала закрой предыдущий тест клавишей Q.")
        play(name,path,data["id"],args.start,args.live,args.ai)


if __name__=="__main__":
    for sig in (signal.SIGTERM,signal.SIGHUP):
        signal.signal(sig,lambda *_:sys.exit(0))
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print("Ошибка запуска —",error)
        if sys.stdin.isatty():
            input("Enter — закрыть")
        sys.exit(1)
