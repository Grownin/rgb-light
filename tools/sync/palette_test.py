"""Manual fixed-budget colors. No scheduler, firmware effect or reconnect."""
from music_visuals import LEDS

COLORS = {
    "red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1),
    "amber": (3, 2, 0), "teal": (0, 3, 2), "violet": (3, 0, 2),
    "pale": (1, 1, 1),
}
PAIRS = {
    "red-green": ("red", "green"),
    "green-blue": ("green", "blue"),
    "blue-red": ("blue", "red"),
    "amber-teal": ("amber", "teal"),
    "teal-violet": ("teal", "violet"),
    "violet-amber": ("violet", "amber"),
    "pale-blue": ("pale", "blue"),
    "pale-amber": ("pale", "amber"),
}


CONTROLS = {
    "control-teal": ("#000201", "#010101"),
    "control-blue": ("#000102", "#010101"),
    "control-cool": ("#010201", "#010102"),
}


def distribute(weights, budget):
    q, remainders = zip(*(divmod(v * budget, sum(weights)) for v in weights))
    result = list(q)
    for i in sorted(range(3), key=lambda i: -remainders[i])[:budget-sum(q)]:
        result[i] += 1
    return "#" + bytes(result).hex()


def sample(transition, level):
    if type(transition) is not str or transition not in (PAIRS | CONTROLS):
        raise ValueError("Выбери одну пару из списка")
    if type(level) is not int or level not in (2, 3):
        raise ValueError("Для теста выбери 2% или 3%")
    budget = 255*level//100
    if transition in CONTROLS:
        a,b = CONTROLS[transition]
        budget = sum(bytes.fromhex(a[1:]))
    else:
        a,b = (distribute(COLORS[name],budget) for name in PAIRS[transition])
    x,y = [tuple(bytes.fromhex(code[1:])) for code in (a,b)]
    # Two broad intermediate bands with rounded 2:1 and 1:2 RGB
    # blends. Largest remainder keeps the same nonzero budget in all bands.
    bands = (a, distribute(tuple(2*m+n for m,n in zip(x,y)),budget),
             distribute(tuple(m+2*n for m,n in zip(x,y)),budget), b)
    return (a,b),[bands[i * len(bands) // LEDS] for i in range(LEDS)]


# An explicitly selected probe is one static hardware command, not a sequence.
_PAIR_BANK = {
    "": ("#010201", "#010102"),
    "53-": ("#020003", "#020300"),
    "63-": ("#020103", "#020301"),
    "54-": ("#010103", "#010301"),
    "43-": ("#010003", "#010300"),
    "74-": ("#040003", "#040300"),
    "21-": ("#010001", "#010100"),
}
PROBES = {
    "fill-a-2": ("diy_fill", "#010201", 2, "a"),
    "fill-b-2": ("diy_fill", "#010102", 2, "b"),
    "fill-a-3": ("diy_fill", "#010201", 3, "a"),
    "fill-b-3": ("diy_fill", "#010102", 3, "b"),
}
for _label, _codes in _PAIR_BANK.items():
    PROBES["bulk-"+_label+"aba"]=("diy_upload",_codes,None,"aba")
    PROBES["bulk-"+_label+"bab"]=("diy_upload",_codes[::-1],None,"bab")


def _raw(code):
    if (type(code) is not str or len(code)!=7 or not code.startswith("#")
            or any(ch not in "0123456789abcdef" for ch in code[1:])):
        raise ValueError("Некорректный raw RGB")
    channels=bytes.fromhex(code[1:])
    if sum(channels)>7:
        raise ValueError("Код вне низкого цифрового бюджета")
    return channels


def make_probe(probe, boundaries=(47,111), led_count=LEDS):
    if type(probe) is not str or probe not in PROBES:
        raise ValueError("Неизвестный статический образец")
    if type(led_count) is not int or not 3<=led_count<=400:
        raise ValueError("Некорректная длина ленты")
    route, raw, brightness, layout=PROBES[probe]
    if route=="diy_fill":
        _raw(raw)
        codes=[raw]
        payload={"leds":led_count,"rgb":raw[1:],"brightness":brightness}
        geometry={"layout":"uniform","led_count":led_count}
        view=layout
    else:
        if (type(boundaries) not in (tuple,list) or len(boundaries)!=2
                or any(type(x) is not int for x in boundaries)
                or not 0<boundaries[0]<boundaries[1]<led_count):
            raise ValueError("Нужны сохранённые границы карты комнаты")
        a,b=boundaries
        first,second=raw
        if sorted(_raw(first))!=sorted(_raw(second)) or first==second:
            raise ValueError("Коды не сохраняют цифровой бюджет и пик")
        codes=[first,second]
        payload={"runs":[[a,first],[b-a,second],[led_count-b,first]]}
        geometry={"layout":layout,"led_count":led_count,"boundaries":[a,b]}
        view="gradient"
    return dict(transition=probe,route=route,view=view,brightness=brightness,
                codes=codes,payload=payload,geometry=geometry)


def wire_arguments(descriptor):
    """Derive the one vendor call from a server-created exact descriptor."""
    if type(descriptor) is not dict or not isinstance(descriptor.get("payload"),dict):
        raise ValueError("Некорректный образец команды")
    if "geometry" in descriptor:
        geom=descriptor["geometry"]
        if type(geom) is not dict or descriptor!=make_probe(
                descriptor.get("transition"),geom.get("boundaries"),geom.get("led_count")):
            raise ValueError("Образец отличается от разрешённой геометрии")
    route=descriptor.get("route")
    body=descriptor["payload"]
    if route=="diy_fill":
        if set(body)!={"rgb","brightness","leds"} or type(body["rgb"]) is not str:
            raise ValueError("Некорректная заливка")
        channels=_raw("#"+body["rgb"])
        if (type(body["brightness"]) is not int or body["brightness"] not in (2,3)
                or type(body["leds"]) is not int or not 1<=body["leds"]<=400
                or sum(channels)>255*body["brightness"]//100):
            raise ValueError("Некорректная яркость или длина заливки")
        return route,dict(body)
    if route=="diy_upload" and set(body)=={"runs"}:
        runs=body["runs"]
        if type(runs) is not list or not 1<=len(runs)<=400:
            raise ValueError("Некорректные серии")
        out=[]
        for row in runs:
            if type(row) is not list or len(row)!=2 or type(row[0]) is not int or not 1<=row[0]<=400:
                raise ValueError("Некорректная длина серии")
            _raw(row[1])
            if len(out)+row[0]>400:
                raise ValueError("Слишком длинная лента")
            out.extend([row[1]]*row[0])
        return route,{"pixels":out}
    raise ValueError("Неизвестный маршрут образца")
