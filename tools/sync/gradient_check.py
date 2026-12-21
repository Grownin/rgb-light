"""Blue → violet → red. Compare direct fill, pixel diffusion and native gradient."""
import time
from engine import LEDS, native_gradient


def ramp(brightness):
    if brightness not in (1,2):
        raise ValueError("Для этого теста нужна яркость 1 или 2%")
    n=255*brightness//100
    return [bytes((r,0,n-r)).hex() for r in range(n+1)]


def sweep(brightness):
    # Coprime stride distributes neighbours in time. Each LED changes one
    # channel unit at a time, with at most one unit between any two LEDs.
    for level,rgb in enumerate(ramp(brightness)[1:]):
        for k in range(LEDS):
            yield (77*k+level*31)%LEDS,rgb


def run(proxy,b,check,wait,log):
    colors=ramp(b)
    def fill(rgb):
        check()
        proxy.api("diy_fill",leds=LEDS,rgb=rgb,brightness=b)

    def begin(stage,description):
        print(f"\n{stage} · {description}",flush=True)
        log(dict(stage=stage,description=description))
        return time.monotonic()

    start=begin("4A","12 с · Вся лента одновременно. Синий → фиолетовый → красный и обратно.")
    path=colors[1:]+colors[-2::-1]
    for i,rgb in enumerate(path,1):
        wait(start+12*i/len(path),start,"4A",log)
        sent=time.monotonic()
        fill(rgb)
        log(dict(stage="4A",rgb=rgb,ms=round((time.monotonic()-sent)*1000)))
    wait(time.monotonic()+1,start,"4A",log)

    start=begin("4B","Плавный переход по одному диоду от синего к красному. Смотри с расстояния.")
    total=(len(colors)-1)*LEDS
    for i,(index,rgb) in enumerate(sweep(b)):
        wait(time.monotonic()+.001,start,"4B",log)
        check()
        sent=time.monotonic()
        proxy.api("diy_pixel",leds=LEDS,index=index,rgb=rgb,brightness=b)
        log(dict(stage="4B",at=round(sent-start,3),index=index,rgb=rgb,
                 ms=round((time.monotonic()-sent)*1000)))
        if (i+1)%100==0:
            print(f"  {100*(i+1)//total}%",flush=True)
    wait(time.monotonic()+1,start,"4B",log)

    start=begin("4C","24 с · Встроенный перелив контроллера. Первый переход между режимами пропусти.")
    check()
    proxy.api("diy",on=False,keep=True)
    try:
        check()
        native_gradient(proxy,b,70)
        for i in range(1,25):
            wait(start+i,start,"4C",log)
            check()
    finally:
        check()
        proxy.api("color",rgb="0000ff",brightness=b)
    print("\nГотово. Сравни плавность 4A, 4B и 4C.")
