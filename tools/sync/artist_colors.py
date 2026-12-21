"""Optional per-artist hue. Read the user's text file on track selection only."""
import colorsys
import json
from pathlib import Path
import re
from pilot_forms import ROOT

FILE = ROOT/"Цвета групп.txt"
if not FILE.exists():
    FILE = Path.home()/"Рабочий стол"/"RGB Light — тесты"/"Цвета групп.txt"
COLORS = {
    "красный":"ff0000", "алый":"ff1800", "бордовый":"9c002a", "оранжевый":"ff7700",
    "янтарный":"ffad00", "жёлтый":"ffdd00", "золотой":"ffbf00", "лайм":"80ff00",
    "зелёный":"00ff00", "изумрудный":"00dd68", "мятный":"44ffac", "бирюзовый":"00ffc8",
    "голубой":"009fff", "синий":"0022ff", "индиго":"4000ff", "фиолетовый":"8200ff",
    "сиреневый":"bd6dff", "розовый":"ff428c", "малиновый":"ff005d",
    "пурпурный":"fc00c9", "белый":"ffffff",
}

def key(value):
    return " ".join(value.casefold().replace("ё","е").split())


def parse(value):
    code = {key(n):v for n,v in COLORS.items()}.get(key(value),value.strip().lstrip("#"))
    if not re.fullmatch("[a-fA-F0-9]{6}",code) or code=="000000":
        return None
    return colorsys.rgb_to_hsv(*(x/255 for x in bytes.fromhex(code)))


def palette(text):
    text=key(text).split("(")[0].replace("ораньж","оранж").replace("орньж","оранж")
    text=text.replace("красынй","красный").replace("красно ","красный ").replace("оранжево ","оранжевый ")
    text=text.replace("желтый ближе к оранжевому","янтарный")
    values=[]
    for token in re.findall(r"#[a-f0-9]{6}|[а-яa-z0-9]+",text):
        hsv=parse("фиолетовый" if token=="фиол" else token)
        if hsv is not None:
            values.append(hsv)
    return values if len(values)>1 else values[0] if values else None


def settings(name):
    try:
        tags=json.loads((ROOT/"catalog.json").read_text())[name]["tags"]
        tags={key(k).replace("_",""):key(v) for k,v in tags.items()}
        choices={}
        for line in FILE.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if "|" in line:
                fields=line.split("|",2)
                if len(fields)!=3:
                    continue
                artist,genres,value=fields
            else:
                artist,_,value=line.partition("=")
                genres="авто"
            choices[key(artist)]=(palette(value),key(genres))
        for field in ("albumartist","artist"):
            artist=tags.get(field,"")
            if artist in choices:
                return (*choices[artist],tags.get("genre",""))
        return None,"авто",tags.get("genre","")
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return None,"авто",""


def lookup(name):
    return settings(name)[0]


def apply(frame,base,f):
    if base is None or f.get("layer") in ("ivory","steps","rose") or f.get("passage") in ("pink","piano"):
        return frame
    import math
    result=[]
    for i,rgb in enumerate(frame):
        hue,_,v=colorsys.rgb_to_hsv(*rgb)
        if isinstance(base,list):
            phase=f.get("palette_phase",0.)+i*4.7/len(frame)
            p=(len(base)-1)*(.5-.5*math.cos(phase))
            j=min(int(p),len(base)-2)
            a,b=base[j:j+2]
            u=p-j
            delta=(b[0]-a[0]+.5)%1-.5
            h=(a[0]+delta*u)%1 if a[1]*b[1] else (a if a[1] else b)[0]
            s=a[1]+(b[1]-a[1])*u
        else:
            h,s,_=base
            h=(h+((hue+.5)%1-.5)*.16)%1
        result.append(colorsys.hsv_to_rgb(h,s,v))
    return result
