#!/usr/bin/python3 -B
"""Run RGB Light without a terminal, with one application window per user."""
import fcntl
import http.client
import json
import os
import re
from pathlib import Path
import shutil
import signal
import socket
import subprocess as sp
import sys
import time

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "rgb-light-0.2.24"
APP_ID = "local.rgb.LightRelease0224"


def service_ready():
    client = http.client.HTTPConnection("127.0.0.1", 8815, timeout=.7)
    try:
        client.request("GET", "/__sync/state", headers={"X-Sync": "1"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError("Порт 8815 занят другим приложением.")
        state = json.loads(response.read(2*1024*1024))
        if not isinstance(state, dict) or "device" not in state or "preview" not in state:
            raise RuntimeError("На порту 8815 нет RGB Light.")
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


def apply_window_appearance(window, log):
    """Per-window opacity/blur in Hyprland, no global rule or config edits."""
    ctl=shutil.which("hyprctl")
    if not ctl or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return
    until=time.monotonic()+5.
    while time.monotonic()<until and window.poll() is None:
        try:
            clients=sp.run([ctl,"-j","clients"],capture_output=True,text=True,timeout=1.5,check=True)
            rows=json.loads(clients.stdout)
            addresses=[c["address"] for c in rows if (c.get("class")==APP_ID and c.get("initialClass")==APP_ID
                       and isinstance(c.get("address"),str) and re.fullmatch(r"0x[0-9a-fA-F]+",c["address"]))]
            if not addresses:
                time.sleep(.12)
                continue
            for address in addresses:
                # Only the exact application class; never change the focused window implicitly.
                for key,value in (("opaque","0"),("no_blur","0"),("opacity","0.8"),
                                  ("opacity_inactive","0.8"),("opacity_override","1"),("opacity_inactive_override","1")):
                    cmd=f'hl.dsp.window.set_prop({{ prop = "{key}", value = "{value}", window = "address:{address}" }})'
                    result=sp.run([ctl,"dispatch",cmd],capture_output=True,text=True,timeout=2)
                    if result.returncode or "ok" not in result.stdout.lower():
                        print("Hyprland appearance:",key,result.stdout.strip(),result.stderr.strip(),file=log,flush=True)
                for key in ("opacity","opacity_inactive","opacity_override","opacity_inactive_override","no_blur"):
                    result=sp.run([ctl,"getprop","address:"+address,key],capture_output=True,text=True,timeout=2)
                    print("RGB Light appearance:",key,result.stdout.strip(),file=log,flush=True)
            return
        except (OSError,ValueError,sp.SubprocessError) as exc:
            print("Hyprland appearance:",str(exc),file=log,flush=True)
            return


def stop_owned(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=12)
        except sp.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def previous_service_active():
    for old_port in (8614,8615,8624,8625,8634,8635,8644,8645,8654,8655,8664,8665,8674,8675,8684,8685,8694,8695,8704,8705,8714,8715,8724,8725,8734,8735,8744,8745,8754,8755,8764,8765,8774,8775,8784,8785,8794,8795,8804,8805):
        try:
            with socket.create_connection(("127.0.0.1",old_port),timeout=.2):
                return True
        except ConnectionRefusedError:
            pass
    return False


def launch(log):
    command = window_command()
    service = None
    window = None
    try:
        with (STATE / "startup.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # Existing .1.4 may still own the Bluetooth controller.
            if previous_service_active():
                raise RuntimeError("Закройте предыдущую версию RGB Light перед запуском 0.2.24.")
            if service_ready():
                raise RuntimeError("Закройте уже запущенную версию RGB Light перед тестом 0.2.24.")
            service = sp.Popen([str(ROOT.parents[2] / "start-original.sh"), "--no-browser"],
                               stdout=log, stderr=log, start_new_session=True)
            # Long map publication validates immutable artifacts before the server binds.
            # A fixed 12s startup window is too short as the library grows.
            for _ in range(2500):
                if service.poll() is not None:
                    raise RuntimeError("Служба RGB Light завершилась при запуске.")
                if service_ready():
                    break
                time.sleep(.12)
            else:
                raise RuntimeError("Служба RGB Light не отвечает.")
            window = sp.Popen(command, cwd=Path.home(), stdout=log, stderr=log,
                              start_new_session=True)
        apply_window_appearance(window,log)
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
