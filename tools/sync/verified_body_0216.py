"""One verified read-only primary body shared by three local plan builders.

The successful validation is single-flight for an exact asset key. Heavy
decoded JSON is kept only until all three known builders take it, or briefly
when not all features are enabled. Only compact plans remain in view caches.
"""
from threading import Lock,Timer,local
from contextlib import contextmanager

class ObsoletePlan(Exception):pass
_local=local()
def checkpoint():
    stop=getattr(_local,"stop",None)
    if stop is not None and stop():raise ObsoletePlan
def checkpoint_every(i,period=256):
    if i%period==0:checkpoint()
@contextmanager
def cancellation(stop):
    prior=getattr(_local,"stop",None);_local.stop=stop
    try:yield
    finally:_local.stop=prior

class VerifiedBodyPool:
    def __init__(self,ttl=8.):
        self.lock=Lock();self.entry=None;self.timer=None;self.ttl=ttl
    def _clear(self):
        self.entry=None
        if self.timer:self.timer.cancel();self.timer=None
    def clear(self):
        with self.lock:self._clear()
    def expire(self,ticket):
        with self.lock:
            if self.entry is not None and self.entry[0] is ticket:self._clear()
    def get(self,key,role,maker):
        if role not in ("primary","envelope","arrangement"):return maker()
        # Only successful validated bodies are published. A failed source
        # does not poison another view's ability to report the reason.
        with self.lock:
            checkpoint()
            if self.entry is None or self.entry[1]!=key:
                self._clear()
                value=maker()
                ticket=object();self.entry=(ticket,key,value,set())
                self.timer=Timer(self.ttl,self.expire,args=(ticket,))
                self.timer.daemon=True;self.timer.start()
            ticket,k,value,used=self.entry
            used.add(role)
            if len(used)==3:self._clear()
            return value

POOL=VerifiedBodyPool()
