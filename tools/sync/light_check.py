#!/usr/bin/python3 -B
"""Visual isolation of frame-upload flicker and colour quantization, without audio."""
import argparse
import fcntl
import json
import select
import sys
import termios
import time
import tty
from contextlib import contextmanager
from datetime import datetime

from engine import DEVICE, LEDS, LIMIT, Proxy
from pilot_play import ROOT, ready, request

STAGES = {
    1: [("1A",8,"Неподвижный синий. Новых команд нет."),
        ("1B",10,"Тот же синий. Повторяю кадр каждые полсекунды."),
        ("1C",10,"Меняется только крайний диод. Смотри на середину ленты.")],
    2: [("2A",18,"Синий → фиолетовый → синий. Все диоды меняются вместе."),
        ("2B",18,"Тот же переход. Соседние диоды меняются по очереди.")],
    3: [("3A",8,"Прямая заливка. Повторяю тот же синий цвет."),
        ("3B",8,"Прямая заливка. Синий и фиолетовый по очереди."),
        ("3C",8,"Меняется один диод в центре. Следи за остальными."),
        ("3D",8,"Обычная команда цвета без DIY. Синий и фиолетовый по очереди.")],
}
STEP=.5


def pixels(stage,index,brightness):
    if type(brightness) is not int or not 1<=brightness<=LIMIT:
        raise ValueError("Некорректная яркость")
    budget=255*brightness//100
    def color(red):
        return "#"+bytes((red,0,budget-red)).hex()
    if stage.startswith("3"):
        blue=[color(0)]*LEDS
        if stage=="3A" or index%2==0:
            return blue
        if stage=="3C":
            blue[LEDS//2]=color(budget)
            return blue
        return [color(budget//2 if budget>=4 else budget)]*LEDS
    if stage.startswith("1"):
        return [color(0)]*(LEDS-1)+[color(int(stage=="1C" and index%2==1))]
    # Both versions follow the same linear curve with exact RGB sum per LED.
    peak=(budget+1)//2
    target=peak*min(index,36-index)/18
    if stage=="2A":
        return [color(round(target))]*LEDS
    lo=int(target)
    remaining=round((target-lo)*LEDS)
    # Six moving boundaries give at most 12 contiguous runs in a single upload.
    result=[]
    for group in range(6):
        size=(group+1)*LEDS//6-group*LEDS//6
        n=(group+1)*remaining//6-group*remaining//6
        result.extend([color(lo+1)]*n+[color(lo)]*(size-n))
    return result


def plan(stage,seconds,b):
    last=None
    for i in range(round(seconds/STEP)+1):
        frame=pixels(stage,i,b)
        # No command at stage boundaries. 1B deliberately repeats the same data.
        if i and (frame!=last or stage.startswith("3") or stage=="1B"):
            yield i*STEP,frame
        last=frame


def transmit(proxy,stage,frame,b):
    if stage in ("3A","3B","4A"):
        return proxy.api("diy_fill",leds=LEDS,rgb=frame[0][1:],brightness=b)
    if stage=="3C":
        return proxy.api("diy_pixel",leds=LEDS,index=LEDS//2,rgb=frame[LEDS//2][1:],brightness=b)
    if stage=="3D":
        # /color scales RGB internally and clamps nonzero channels to >=2.
        # Choose input codes that yield exactly the same channels as 3B.
        raw=bytes((100*v+b-1)//b for v in bytes.fromhex(frame[0][1:]))
        return proxy.api("color",rgb=raw.hex(),brightness=b)
    return proxy.api("diy_upload",pixels=frame)


@contextmanager
def keyboard():
    fd=sys.stdin.fileno()
    old=termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        yield
    finally:
        termios.tcsetattr(fd,termios.TCSADRAIN,old)


def wait_until(deadline,start,stage,log):
    while True:
        remaining=deadline-time.monotonic()
        if remaining<=0 or not select.select([sys.stdin],[],[],remaining)[0]:
            return
        ch=sys.stdin.read(1)
        if ch.lower() in ("","q","й","\x1b"):
            raise KeyboardInterrupt
        if ch==" ":
            t=round(time.monotonic()-start,2)
            log(dict(stage=stage,mark=t))
            print(f"  Замечено мерцание · {stage} · {t} с",flush=True)


def run(number,log):
    state=ready()
    if state["mode"] not in ("idle","error"):
        raise RuntimeError("Останови синхронизацию в RGB Light и запусти тест снова.")
    b=min(2,state["brightness"])
    initial=pixels("1A",0,b)
    if number==3 and b==1:
        print("На 1% вместо фиолетового будет красный.")
    print(f"Тест {number} · яркость {b}% · Пробел отмечает мерцание · Q завершает тест")
    print("Во время проверки не переключай режимы в RGB Light. В конце останется синий цвет.")
    request(dict(op="connect",brightness=state["brightness"]))
    proxy=Proxy()

    def check():
        current=request()
        if current["mode"]!="idle" or current["brightness"]<b or proxy.api("status")!=DEVICE:
            raise RuntimeError("Сменился режим, устройство или лимит яркости. Тест остановлен.")

    check()
    proxy.api("power",on=True)
    proxy.api("diy",on=True,keep=True)
    transmit(proxy,"4A" if number==4 else STAGES[number][0][0],initial,b)
    log(dict(test=number,brightness=b,start=datetime.now().isoformat()))
    print("Подготовка, первые 3 секунды не оценивай.",flush=True)
    with keyboard():
        start=time.monotonic()
        wait_until(start+3,start,"подготовка",log)
        if number==4:
            from gradient_check import run as gradient
            return gradient(proxy,b,check,wait_until,log)
        for stage,seconds,description in STAGES[number]:
            if stage=="3D":
                print("Выход из DIY. Разовый переход сейчас не оценивай.",flush=True)
                check()
                proxy.api("diy",on=False,keep=True)
                transmit(proxy,stage,initial,b)
                start=time.monotonic()
                wait_until(start+2,start,"подготовка",log)
            print(f"\n{stage} · {seconds} с · {description}",flush=True)
            start=time.monotonic()
            log(dict(stage=stage,seconds=seconds))
            previous=initial
            last_send=start
            for offset,frame in plan(stage,seconds,b):
                wait_until(max(start+offset,last_send+.36),start,stage,log)
                check()
                last_send=time.monotonic()
                transmit(proxy,stage,frame,b)
                log(dict(stage=stage,at=round(last_send-start,3),
                         ms=round((time.monotonic()-last_send)*1000),
                         changed=sum(a!=b for a,b in zip(frame,previous))))
                previous=frame
            wait_until(start+seconds,start,stage,log)
    print("\nГотово. Сравни этапы "+", ".join(x[0] for x in STAGES[number])+".")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("number",type=int,choices=(*STAGES,4))
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    if args.check and args.number==4:
        from gradient_check import sweep,ramp
        print("4A",ramp(2),"4B",len(list(sweep(2))),"4C · эффект 9")
        return
    if args.check:
        for stage,sec,_ in STAGES[args.number]:
            print(stage,len(list(plan(stage,sec,2))),"отправок при 2%")
        return
    ROOT.mkdir(exist_ok=True,parents=True)
    path=ROOT/"light-check.jsonl"
    try:
        with (ROOT/"player.lock").open("a") as lock, path.open("a",buffering=1) as stream:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Сначала закрой предыдущий тест или плеер клавишей Q.")
            run(args.number,lambda row:print(json.dumps(row,ensure_ascii=False),file=stream))
    except KeyboardInterrupt:
        print("\nТест прерван. Сохраняется последний цвет.")
        return
    except Exception as exc:
        print("Тест остановлен.",exc)
    print("Журнал",path)
    if sys.stdin.isatty():
        input("Enter — закрыть окно ")


if __name__=="__main__":
    main()
