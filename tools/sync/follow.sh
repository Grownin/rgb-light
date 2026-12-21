#!/bin/bash
set -eu
cd "$(dirname "$(readlink -f "$0")")"
exec /usr/bin/python3 -B - <<'PY'
from pilot_play import ready,request
from music_follow import AUTO
from pathlib import Path
import os, time, subprocess
log=Path(os.getenv("XDG_STATE_HOME") or Path.home()/".local/state")/"rgb-light"/"auto.log"

def report(message):
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as out:
            print(time.strftime("%F %T"),message,file=out)
    except OSError:
        pass

report("Запуск Авто")
try:
    state=ready()
    report('Панель готова, подключение к гирлянде')
    if AUTO not in state.get('choices',{}).get('pilot',()):
        raise RuntimeError('Закрой старое окно RGB Light и повтори запуск.')
    request(dict(op='music',brightness=state['brightness'],
                 settings=dict(pilot=AUTO,mode='Авто',blink='Мягкий ритм')))
    for delay in (1, 3, 4):
        time.sleep(delay)
        state=request()
        f=state.get("features") or {}
        report(" · ".join(str(x) for x in (state["mode"],state["message"],
               state["settings"]["pilot"],f.get("pilot_status","нет статуса"),
               "зон "+str(len(state.get("zones",[]))))))
        if state["mode"]!="music":
            if state["mode"]=="idle":
                raise RuntimeError(state["message"] or "Музыкальный режим остановлен")
            break
except Exception as exc:
    report(str(exc))
    subprocess.run(['notify-send','RGB Light',str(exc)])
    raise
PY
