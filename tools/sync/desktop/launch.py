#!/usr/bin/python3 -B
"""Run RGB Light without a terminal, with one application window per user."""
import fcntl
import http.client
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import time

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "rgb-light"
APP_ID = "local.rgb.Light"


def service_ready():
    client = http.client.HTTPConnection("127.0.0.1", 8485, timeout=.7)
    try:
        client.request("GET", "/__sync/state", headers={"X-Sync": "1"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError("Порт 8485 занят другим приложением.")
        state = json.loads(response.read(16384))
        if not isinstance(state, dict) or "device" not in state or "preview" not in state:
            raise RuntimeError("На порту 8485 нет RGB Light.")
        if state["preview"]:
            raise RuntimeError("Закройте сеанс предпросмотра и запустите RGB Light снова.")
        return True
    except ConnectionRefusedError:
        return False
    finally:
        client.close()


def window_command():
    window = str(ROOT / "window.py")
    try:
        import gi
        gi.require_version("WebKit", "6.0")
        return [sys.executable, "-B", window]
    except (ImportError, ValueError):
        pass
    if shutil.which("flatpak"):
        installed = sp.check_output(["flatpak", "list", "--runtime", "--columns=ref"],
                                    text=True, timeout=6).splitlines()
        choices = [ref.strip() for ref in installed
                   if ref.startswith("org.gnome.Platform/") and ref.split("/")[-1].isdigit()]
        if choices:
            ref = max(choices, key=lambda name: int(name.split("/")[-1]))
            return ["flatpak", "run", "--command=python3", "--die-with-parent",
                    "--socket=wayland", "--share=ipc", "--share=network", "--device=dri",
                    "--own-name=" + APP_ID, "--filesystem=" + str(ROOT) + ":ro",
                    "runtime/" + ref, "-B", window]
    raise RuntimeError("Не найден WebKitGTK 6.0 или GNOME Platform.")


def stop_owned(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=12)
        except sp.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def launch(log):
    command = window_command()
    service = None
    window = None
    try:
        with (STATE / "startup.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not service_ready():
                service = sp.Popen([str(ROOT.parent / "start.sh"), "--no-browser"],
                                   stdout=log, stderr=log, start_new_session=True)
                for _ in range(100):
                    if service.poll() is not None:
                        raise RuntimeError("Служба RGB Light завершилась при запуске.")
                    if service_ready():
                        break
                    time.sleep(.12)
                else:
                    raise RuntimeError("Служба RGB Light не отвечает.")
            window = sp.Popen(command, cwd=Path.home(), stdout=log, stderr=log,
                              start_new_session=True)
        if window.wait():
            raise RuntimeError("Не удалось открыть окно RGB Light.")
    finally:
        stop_owned(window)
        stop_owned(service)


def main():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    logfile = STATE / "launch.log"
    if logfile.exists() and logfile.stat().st_size > 256000:
        logfile.replace(STATE / "previous.log")
    with logfile.open("a", encoding="utf-8") as log:
        print(time.strftime("%F %T"), "RGB Light", file=log, flush=True)
        try:
            launch(log)
        except Exception as exc:
            print(str(exc), file=log)
            if shutil.which("notify-send"):
                sp.run(["notify-send", "RGB Light", f"{exc}\nЖурнал: {logfile}"], check=False)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
