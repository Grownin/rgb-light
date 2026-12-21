"""Read music-cli metadata away from the capture loop. Audio verifies position."""
import json
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit,unquote

from pilot_forms import ROOT
from neural_map import PREFIX,filename

AUTO='Авто · music CLI'
BUS='org.mpris.MediaPlayer2.music_cli'


def key(s):
    return re.sub(r'[\W_]+','',str(s).casefold())


def identify(meta,catalog):
    uri=urlsplit(meta.get('xesam:url',''))
    path=unquote(uri.path) if uri.scheme in ('','file') else ''
    title=key(meta.get('xesam:title',''))
    artists=meta.get('xesam:artist',[])
    artists={key(x) for x in ([artists] if isinstance(artists,str) else artists) if x}
    album=key(meta.get('xesam:album',''))
    length=meta.get('mpris:length',0)/1e6
    candidates=set()
    for name,item in catalog.items():
        uid=item['id']
        if path and path==item.get('path'):
            return name
        tags={key(k):key(v) for k,v in item['tags'].items()}
        if not title or title not in (tags.get('title'),key(name)):
            continue
        if artists and not artists.intersection((tags.get('artist'),tags.get('albumartist'))):
            continue
        if length and abs(length-int(uid.rsplit('-',1)[1])/8000)>2:
            continue
        if album and tags.get('album') and album!=tags['album']:
            continue
        candidates.add(name)
    return next(iter(candidates)) if len(candidates)==1 else None


def properties():
    from gi.repository import Gio,GLib
    bus=Gio.bus_get_sync(Gio.BusType.SESSION,None)
    reply=bus.call_sync(BUS,'/org/mpris/MediaPlayer2','org.freedesktop.DBus.Properties',
        'GetAll',GLib.Variant('(s)',('org.mpris.MediaPlayer2.Player',)),None,
        Gio.DBusCallFlags.NO_AUTO_START,400,None)
    return reply.unpack()[0]


class Follow:
    def __init__(self):
        self.result=(None,'Ожидаю music')
        self.stop=threading.Event()
        threading.Thread(target=self.run,daemon=True).start()

    def run(self):
        from pilot_sync import Pilot
        old=None
        stamp=None
        while not self.stop.is_set():
            try:
                version=(ROOT/'catalog.json').stat().st_mtime_ns
                if version!=stamp:
                    catalog=json.loads((ROOT/'catalog.json').read_text())
                    paths=json.loads((ROOT/'tracks.json').read_text())
                    from pilot_forms import NAMES
                    for name,path in zip(NAMES,paths):
                        if name in catalog:
                            catalog[name]['path']=path
                    stamp=version
                    old=None
                props=properties()
                playing=props.get('PlaybackStatus')=='Playing'
                name=identify(props.get('Metadata',{}),catalog) if playing else None
                if not name or not filename(catalog[name]['id']).is_file():
                    self.result=(None,'Нет карты · Импакт' if playing else 'Пауза · music')
                    old=None
                elif name!=old:
                    self.result=(None,'Загрузка · '+name)
                    pilot=Pilot()
                    pilot.select(PREFIX+name)
                    if pilot.neural and pilot.tracker:
                        self.result=(pilot,name)
                    else:
                        self.result=(None,'Карта недоступна · Импакт')
                    old=name
            except Exception as exc:
                self.result=(None,'Нет связи с music · Импакт · '+type(exc).__name__)
                old=None
            self.stop.wait(.35)
