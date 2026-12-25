"""Read-only Kitty palette; mirrors Dual Audio's include-based color selection."""
from pathlib import Path
import re
import shlex
import threading
import time

CONFIG = Path.home()/".config/kitty/kitty.conf"
HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
KEYS = frozenset({"background","foreground","cursor","cursor_text_color",
                  "active_border_color","inactive_border_color","inactive_tab_foreground",
                  "selection_background","color1","color2","color3","color4","color7","color8","color15",
                  "active_tab_foreground","active_tab_background","background_opacity"})
MAX_FILES=24
MAX_BYTES=256*1024

def palette(path=CONFIG):
    data={}; active=set(); total=0
    def visit(p, depth=0):
        nonlocal total
        if depth>12 or total>=MAX_FILES:return
        try:
            p=p.expanduser().resolve()
            if p in active or not p.is_file() or p.stat().st_size>MAX_BYTES:return
            lines=p.read_text(encoding="utf-8",errors="replace").splitlines()
        except (OSError,RuntimeError):return
        active.add(p);total+=1
        try:
            for line in lines:
                parts=line.split()
                if len(parts)<2 or parts[0].startswith("#"):continue
                key,val=parts[:2]
                if key=="include":
                    try:
                        item=Path(shlex.split(line)[1]).expanduser()
                    except (ValueError,IndexError):continue
                    visit(p.parent/item,depth+1)
                elif key=="background_opacity":
                    # Same config source; compositor opacity is deliberately
                    # independent of the terminal background opacity.
                    continue
                elif key in KEYS and HEX.fullmatch(val):
                    data[key]=val.lower()
        finally:active.remove(p)
    visit(Path(path))
    return data

def mix(a,b,t):
    x=bytes.fromhex(a[1:]);y=bytes.fromhex(b[1:])
    return "#"+"".join(f"{round(u+(v-u)*t):02x}" for u,v in zip(x,y))

def tokens(data):
    if not data or "background" not in data or "foreground" not in data:return {}
    bg=data["background"];fg=data["foreground"]
    accent=data.get("active_border_color",data.get("cursor",data.get("color2",fg)))
    ok=data.get("color3",data.get("color2",accent))
    muted=data.get("inactive_tab_foreground",data.get("color7",mix(bg,fg,.65)))
    error=data.get("color1","#f3a3a5")
    inv=data.get("cursor_text_color",bg)
    border=data.get("inactive_border_color",mix(bg,fg,.22))
    return {
        "--bg":bg,"--card":mix(bg,fg,.045),"--card-border":border,
        "--text":fg,"--muted":muted,"--track":mix(bg,fg,.14),
        "--accent":accent,"--accent-text":inv,"--error":error,"--ok":ok,
        "--term-header":mix(bg,fg,.02),"--term-workspace":mix(bg,fg,.025),
        "--term-panel":mix(bg,fg,.055),"--term-low":mix(bg,fg,.018),
        "--term-button":mix(bg,fg,.075),"--term-hover":mix(bg,accent,.16),
        "--term-pressed":mix(bg,accent,.22),"--term-primary":mix(bg,accent,.14),
        "--term-primary-border":mix(bg,accent,.50),"--term-primary-text":fg,
        "--term-active":mix(bg,ok,.20),"--term-active-border":mix(bg,ok,.50),
        "--term-active-text":fg,"--term-active-caption":ok,
        "--term-danger-border":mix(bg,error,.42),"--term-track":mix(bg,fg,.20),
        "--term-range-border":mix(accent,fg,.35),"--term-graph":mix(bg,fg,.012),
    }

class KittyTheme:
    def __init__(self,path=CONFIG,clock=time.monotonic):
        self.path=Path(path);self.clock=clock;self.lock=threading.Lock()
        self.updated=-1e20;self.current={};self.revision=0
    def snapshot(self):
        with self.lock:
            now=self.clock()
            if now-self.updated>=2:
                self.updated=now
                fresh=tokens(palette(self.path))
                # Keep previous successful result during atomic theme switching.
                if fresh and fresh!=self.current:
                    self.current=fresh;self.revision+=1
            return {"source":"kitty" if self.current else "default","revision":self.revision,"colors":dict(self.current)}
