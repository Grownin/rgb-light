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


def identify(meta,catalog,*,path_index=None):
    if not isinstance(meta, dict) or not isinstance(catalog, dict):
        return None
    value=meta.get('xesam:url','')
    explicit_url=bool(value)
    try:
        uri=urlsplit(value) if isinstance(value,str) else urlsplit('')
    except ValueError:
        return None
    path=unquote(uri.path) if uri.scheme=='file' and uri.netloc in ('','localhost') else ''
    # A provided URL identifies a concrete recording. Do not substitute a
    # same-title recording merely because the concrete path is not known.
    if explicit_url and (not path.startswith('/') or uri.query or uri.fragment or '\0' in path):
        return None
    title=key(meta.get('xesam:title') or '')
    names=meta.get('xesam:artist')
    names=[names] if isinstance(names,str) else names
    artists={key(x) for x in names if isinstance(x,str) and x} if isinstance(names,(list,tuple)) else set()
    album=key(meta.get('xesam:album') or '')
    duration=meta.get('mpris:length')
    duration=duration/1e6 if type(duration) is int and duration>0 else None
    def ordinal(v):
        if type(v) is int:return v if 0<v<10000 else None
        if isinstance(v,str) and re.fullmatch(r"\s*\d{1,4}(?:\s*/\s*\d{1,4})?\s*",v):
            v=int(v.split('/')[0]);return v if 0<v<10000 else None
        return None
    track_number=ordinal(meta.get('xesam:trackNumber'))
    disc_number=ordinal(meta.get('xesam:discNumber'))
    exact, candidates, same_recording=set(),set(),set()
    # Runtime follows use a per-catalog-revision exact path index. Keep the
    # pure public function usable by older callers and synthetic fixtures.
    rows=((name,catalog.get(name)) for name in path_index.get(path,())) if path and path_index is not None else catalog.items()
    for name,item in rows:
        if not isinstance(name,str) or not isinstance(item,dict):
            continue
        if path:
            if path==item.get('path'):
                try:
                    length=int(item['id'].rsplit('-',1)[1])/8000
                    if duration is None or abs(duration-length)<=2:exact.add(name)
                except (AttributeError,KeyError,TypeError,ValueError,IndexError):
                    pass
            continue
        if not title or duration is None:
            continue
        try:
            uid=item['id']
            length=int(uid.rsplit('-',1)[1])/8000
            raw_tags={key(k):v for k,v in item['tags'].items()}
            tags={k:key(v) for k,v in raw_tags.items()}
        except (AttributeError,KeyError,TypeError,ValueError,IndexError):
            continue
        delta=abs(duration-length)
        if delta>2:
            continue
        # Disambiguate only where BOTH sides provide a validated ordinal.
        wanted_track=ordinal(raw_tags.get('tracknumber',raw_tags.get('track')))
        wanted_disc=ordinal(raw_tags.get('discnumber',raw_tags.get('disc')))
        if ((track_number is not None and wanted_track is not None and track_number!=wanted_track)
            or (disc_number is not None and wanted_disc is not None and disc_number!=wanted_disc)):
            continue
        album_ok=not (album and tags.get('album') and album!=tags['album'])
        tagged_artists = {a for a in (tags.get('artist'),tags.get('albumartist')) if a}
        if tags.get('title') and tagged_artists:
            if title == tags['title'] and artists.intersection(tagged_artists):
                if album_ok:
                    candidates.add(name)
                elif delta<=1.0:
                    # A recording may be present on an album and a single.
                    # Exact title/artist, close duration, and unique candidate.
                    # Playback STILL requires the original audio fingerprint.
                    same_recording.add(name)
            continue
        if not album_ok:
            continue
        file_path = item.get('path')
        if not isinstance(file_path,str) or not file_path.startswith("/"):
            continue
        # A small subset of imported files has no title/artist tags. Compare
        # exact deterministic local names only, still requiring duration and
        # later a lock from the original fingerprint on the actual audio.
        basename = Path(file_path).stem
        encoded_title = name.rsplit(" — ",1)[-1]
        # Permit only removal of the leading CD track number, not a fuzzy
        # title or arbitrary partial match.
        aliases = {key(n) for n in (basename, encoded_title,
                    re.sub(r"^\s*\d{1,3}[. _-]+","",basename),
                    re.sub(r"^\s*\d{1,3}[. _-]+","",encoded_title))}
        if title in aliases and (not artists or not tagged_artists or artists.intersection(tagged_artists)):
            candidates.add(name)
    matches=exact if explicit_url else candidates or same_recording
    return next(iter(matches)) if len(matches)==1 else None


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
                    from catalog_index_0216 import snapshot,CatalogIndex
                    catalog=snapshot(ROOT).rows_copy()
                    try:
                        paths=json.loads((ROOT/'tracks.json').read_text())
                    except (OSError,ValueError):
                        paths=[]
                    if not isinstance(paths,list):
                        paths=[]
                    from pilot_forms import NAMES
                    for name,path in zip(NAMES,paths):
                        if name in catalog:
                            catalog[name]['path']=path
                    path_index=CatalogIndex(catalog).by_path
                    stamp=version
                    old=None
                props=properties()
                playing=props.get('PlaybackStatus')=='Playing'
                name=identify(props.get('Metadata',{}),catalog,path_index=path_index) if playing else None
                if not name or not filename(catalog[name]['id']).is_file():
                    self.result=(None,'Нет однозначной карты C · новые команды не отправляются' if playing else 'Пауза music CLI · новые команды не отправляются')
                    old=None
                elif name!=old:
                    self.result=(None,'Загрузка · '+name)
                    pilot=Pilot()
                    pilot.select(PREFIX+name)
                    if pilot.neural and pilot.tracker:
                        self.result=(pilot,name)
                    else:
                        self.result=(None,'Карта C недоступна · новые команды не отправляются')
                    old=name
            except Exception as exc:
                self.result=(None,'Нет связи с music CLI · новые команды не отправляются · '+type(exc).__name__)
                old=None
            self.stop.wait(.35)


def observed_properties():
    """Read only the *unique* current D-Bus owner, no activation or calls to
    Player methods. A midpoint stamp bounds the time of Position observation."""
    import time
    from gi.repository import Gio,GLib
    bus=Gio.bus_get_sync(Gio.BusType.SESSION,None)
    owner=bus.call_sync("org.freedesktop.DBus","/org/freedesktop/DBus",
        "org.freedesktop.DBus","GetNameOwner",GLib.Variant("(s)",(BUS,)),None,
        Gio.DBusCallFlags.NO_AUTO_START,200,None).unpack()[0]
    begin=time.monotonic()
    props=bus.call_sync(owner,'/org/mpris/MediaPlayer2','org.freedesktop.DBus.Properties',
        'GetAll',GLib.Variant('(s)',('org.mpris.MediaPlayer2.Player',)),None,
        Gio.DBusCallFlags.NO_AUTO_START,250,None).unpack()[0]
    end=time.monotonic()
    if end-begin>.35:raise RuntimeError("stale MPRIS response")
    return owner,props,(begin+end)/2


class FollowAnchored:
    """New optional tracker metadata lane. No I/O inside the producer.
    An atomic tuple contains the exact map, user-visible status and observation.
    A retained map is reused on pause, but never emitted while paused.
    """
    def __init__(self,reader=observed_properties,clock=None):
        import time
        from sync_position import AnchorObserver
        self.reader=reader;self.clock=clock or time.monotonic
        self.observer=AnchorObserver()
        self.signal_watch=reader is observed_properties
        self.dirty=False
        self.view=(None,"Ожидаю позицию music CLI",None)
        self.stop=threading.Event()
        threading.Thread(target=self.run,daemon=True).start()

    def invalidate_signal(self,sender,signal,changed=None):
        old=self.observer.last
        if old is None or old.identity is None or sender!=old.identity[0]:
            return False
        reason=None;state=None
        if signal=="Seeked":reason="seek-signal"
        elif signal=="PropertiesChanged" and isinstance(changed,dict):
            playback=changed.get("PlaybackStatus")
            if playback in ("Playing","Paused","Stopped") and playback!=old.state:
                reason="playback-signal";state=playback
            metadata=changed.get("Metadata")
            if isinstance(metadata,dict) and metadata.get("mpris:trackid") not in (None,old.identity[1]):
                reason="track-signal"
            if "Rate" in changed:
                val=changed["Rate"]
                if type(val) not in (int,float) or abs(val-1.)>=.001:
                    reason="rate-signal"
        if reason is None:return False
        anchor=self.observer.invalidate(reason,self.clock(),state)
        self.view=(None,"Изменилось состояние плеера · повторная сверка",anchor)
        self.dirty=True
        return True

    def run(self):
        context=bus=None;subscriptions=[]
        if self.signal_watch:
            try:
                from gi.repository import Gio,GLib
                context=GLib.MainContext.new();context.push_thread_default()
                bus=Gio.bus_get_sync(Gio.BusType.SESSION,None)
                def callback(_bus,sender,_path,_interface,signal,params,_data):
                    try:
                        if signal=="Seeked":self.invalidate_signal(sender,signal)
                        elif signal=="PropertiesChanged":
                            _,changed,_=params.unpack()
                            self.invalidate_signal(sender,signal,changed)
                    except (TypeError,ValueError):pass
                subscriptions.append(bus.signal_subscribe(BUS,"org.mpris.MediaPlayer2.Player",
                    "Seeked","/org/mpris/MediaPlayer2",None,Gio.DBusSignalFlags.NONE,callback,None))
                subscriptions.append(bus.signal_subscribe(BUS,"org.freedesktop.DBus.Properties",
                    "PropertiesChanged","/org/mpris/MediaPlayer2","org.mpris.MediaPlayer2.Player",
                    Gio.DBusSignalFlags.NONE,callback,None))
            except Exception:
                # Some MPRIS implementations do not provide signals: the
                # read-only 150ms polling lane still handles discontinuities.
                if bus is not None:
                    for sub in subscriptions:bus.signal_unsubscribe(sub)
                if context is not None:context.pop_thread_default()
                context=bus=None;subscriptions=[]
        try:self._loop(context)
        finally:
            if bus is not None:
                for sub in subscriptions:bus.signal_unsubscribe(sub)
            if context is not None:context.pop_thread_default()

    def _wait(self,context):
        if context is None:
            self.stop.wait(.15);return
        end=self.clock()+.15;self.dirty=False
        while not self.stop.is_set() and self.clock()<end:
            # Bound event handling; a flood of unrelated properties cannot
            # starve the fresh Position query.
            for _ in range(16):
                if not context.pending():break
                context.iteration(False)
            if self.dirty:return
            self.stop.wait(min(.02,max(0.,end-self.clock())))

    def _loop(self,context):
        from pilot_sync import Pilot
        stamp=None;catalog={};pilot=None;identity=None
        while not self.stop.is_set():
            try:
                version=(ROOT/'catalog.json').stat().st_mtime_ns
                if version!=stamp:
                    from catalog_index_0216 import snapshot,CatalogIndex
                    catalog=snapshot(ROOT).rows_copy()
                    try:paths=json.loads((ROOT/'tracks.json').read_text())
                    except (OSError,ValueError):paths=[]
                    if not isinstance(paths,list):paths=[]
                    from pilot_forms import NAMES
                    for name,path in zip(NAMES,paths):
                        if name in catalog:catalog[name]['path']=path
                    path_index=CatalogIndex(catalog).by_path
                    if stamp is not None:
                        self.view=(None,"Каталог изменился · повторная сверка",self.observer.unavailable(self.clock()))
                    stamp=version;identity=None;pilot=None
                owner,props,at=self.reader()
                name=identify(props.get('Metadata',{}),catalog,path_index=path_index)
                uid=catalog[name]['id'] if name and filename(catalog[name]['id']).is_file() else None
                anchor=self.observer.observe(owner,uid,props,at)
                if anchor.identity!=identity:
                    pilot=None;identity=anchor.identity
                # Publish invalidation immediately before any potentially slow map load.
                if not anchor.usable(self.clock()):
                    label={"Paused":"Пауза music CLI","Stopped":"Плеер остановлен"}.get(anchor.state,
                        "Нет свежей позиции music CLI" if uid else "Нет однозначной карты C")
                    self.view=(None,label+" · новые команды не отправляются",anchor)
                else:
                    if pilot is None:
                        self.view=(None,"Загрузка · "+name,anchor)
                        loaded=Pilot();loaded.select(PREFIX+name)
                        if loaded.neural and loaded.tracker:pilot=loaded
                    self.view=(pilot,name if pilot is not None else "Карта C недоступна",anchor)
            except Exception as exc:
                anchor=self.observer.unavailable(self.clock())
                self.view=(None,"Нет связи с music CLI · "+type(exc).__name__,anchor)
                pilot=None;identity=None
            self._wait(context)


def source_diagnostic(reader=properties):
    """Snapshot only: no audio, playback methods, Bluetooth or selection changes."""
    try:
        from catalog_index_0216 import snapshot,CatalogIndex
        catalog=snapshot(ROOT).rows_copy()
        try:paths=json.loads((ROOT/'tracks.json').read_text())
        except (OSError,ValueError):paths=[]
        if not isinstance(paths,list):paths=[]
        from pilot_forms import NAMES
        for name,path in zip(NAMES,paths):
            if name in catalog:catalog[name]['path']=path
        props=reader();m=props.get('Metadata',{});m=m if isinstance(m,dict) else {}
        title=str(m.get('xesam:title') or '')[:200];artist=m.get('xesam:artist')
        if isinstance(artist,(list,tuple)):artist=', '.join(str(x) for x in artist)
        artist=str(artist or '')[:200];status=props.get('PlaybackStatus')
        name=identify(m,catalog,path_index=CatalogIndex(catalog).by_path)
        ready=bool(name and filename(catalog[name]['id']).is_file())
        duration=m.get('mpris:length');duration=round(duration/1e6,2) if type(duration) is int and duration>0 else None
        return {"status":status if status in ("Playing","Paused","Stopped") else "Unknown","artist":artist,"title":title,"duration_s":duration,"map":name if ready else None,"ready":ready,"exact_expected":False,"playing":status=="Playing"}
    except Exception as exc:
        return {"status":"Unavailable","ready":False,"map":None,"exact_expected":False,"playing":False,"reason":type(exc).__name__}
