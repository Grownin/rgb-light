"""Optional C sender policy. Pure decisions; no clocks, threads, device I/O or persistence."""
from collections import deque
from math import isfinite


def number(x):
    return type(x) in (float, int) and isfinite(x)


class Epoch:
    """Caller synchronizes observe/check. Use the raw player position, not the advanced C event cursor."""
    def __init__(self):
        self.key = self.pos = self.at = None
        self.locked = False
        self.token = 0

    def source(self, key):
        if key != self.key:
            self.key, self.pos, self.at, self.locked = key, None, None, False
            self.token += 1
            return True
        return False

    def observe(self, locked, pos, now):
        locked = bool(locked and number(pos))
        seek = (locked and self.locked and self.at is not None and
                (pos < self.pos - .24 or pos - self.pos > max(0., now-self.at) + .48))
        if locked != self.locked or seek:
            self.token += 1
        self.locked, self.pos, self.at = locked, pos if locked else None, now
        return self.token

    def valid(self, token):
        return self.locked and token == self.token


SPECIAL = ("native_gradient","ai_gap","ai_fade","ai_relight","ai_blackout","ai_cool_tail",
           "ai_snare","ai_drum","ai_fill","ai_return","ai_relax","ai_entry","ai_fifth",
           "ai_pair","ai_omit","ai_trail","ai_lattice","ai_sparse")
ACTIVE = ("drum","lit","impact","whole","ai_strong","ai_cut","ai_crest")

def mandatory(f):
    return any(f.get(k) for k in ACTIVE) or any(k in f for k in SPECIAL)

def protected(f):
    if mandatory(f) or not f.get('mapped') or f.get('hold') or f.get('reserve_bass'):
        return True
    k,n = f.get('kick_age'), f.get('next_kick')
    return not (number(k) and number(n) and k >= (22 if k+n<=72 else 31) and n>=0)


def fill_key(color, brightness, count=200):
    return ("fill", color, brightness, count)

def bulk_key(pixels):
    # The DIY-upload endpoint carries no separate global brightness argument.
    return ("bulk",tuple(pixels))

def packet_bin(runs):
    return (runs+13)//14 if type(runs) is int and runs>0 else 0


class Lane:
    def __init__(self):
        self.samples = deque(maxlen=6)
        self.until, self.strikes = None, 0
        self.prior = None

    def observe(self, now, duration, ordinary=True):
        if not number(duration) or not 0 < duration <= 30: return
        self.samples.append((now,duration,ordinary))
        if self.until is not None and len([1 for t,d,o in self.samples if o and self.until <= t <= now and now-t<=120])>=3:
            self.until=None

    def budget(self, now, max_age=120.):
        if self.until is not None: return None
        values=[d for t,d,o in self.samples if 0<=now-t<=max_age]
        if len(values)>=3: return max(values)
        if self.prior is not None:
            stamp,value=self.prior
            if 0 <= now-stamp <= 12*3600: values.append(value*(1.1 if now-stamp>300 else 1.))
        return max(values,default=None)

    def backoff(self, now):
        self.until=now+(5.,15.,60.)[min(self.strikes,2)]
        self.strikes=min(3,self.strikes+1)


class Policy:
    COMPACT_BOOT_MIN_WINDOW=1.1
    def __init__(self):
        self.epoch=Epoch()
        self.lanes={}
        self.wire=None
        self.wire_epoch=None
        self.compact_bootstrap_restore=None
        self.compact_bootstrap_runs=None

    def lane(self, route):
        return self.lanes.setdefault(route, Lane())

    def ack(self, token, key):
        self.wire_epoch,self.wire=token,key

    def exact(self, token, key):
        return self.wire_epoch==token and self.wire==key

    def restore(self, token, key, f):
        # Ordinary hue-only raw repeats historically keep approved geometry;
        # never turn every repeated mono source into an immediate mono restore.
        return (not self.exact(token,key) and
                (self.wire_epoch!=token or mandatory(f) or
                 (self.wire and self.wire[0]=="fill" and key[0]=="fill" and self.wire[2]!=key[2])))

    def deadline(self, f, generated, now, runs, fill_dt=None):
        if protected(f): return "protected"
        nk,left=f.get("next_kick"),f.get("ai_left")
        if not (number(nk) and number(left) and number(generated) and number(now) and now>=generated):
            return "unknown_deadline"
        route=packet_bin(runs)
        if not route: return "unknown_cost"
        lane=self.lane(route)
        if lane.until is not None: return "cooldown"
        bulk=lane.budget(now)
        direct=self.lane("fill").budget(now)
        if direct is None and number(fill_dt) and .005<=fill_dt<=5.: direct=fill_dt
        if bulk is None or direct is None: return "unknown_cost"
        # next_kick and ai_left refer to the same advanced map cursor, not to wall time now.
        deadline=generated+min(nk/100.,left)
        restore=max(.075,1.8*direct+.025)
        # Historical rapid recovery is a distinct conservative tail budget,
        # never passed off as a regular direct-fill duration.
        if route==1 and self.compact_bootstrap_restore is not None:
            stamp,tail=self.compact_bootstrap_restore
            if 0<=now-stamp<=12*3600.:
                if self.compact_bootstrap_runs is not None:
                    if runs not in self.compact_bootstrap_runs:return "bootstrap_unmeasured_count"
                    # New historical/passive bootstrap does not reshape
                    # quiet intros/outros merely to gather timing evidence.
                    if f.get("ai_section") in ("start","intro","outro","silence","end"):return "bootstrap_quiet_section"
                if deadline-now<self.COMPACT_BOOT_MIN_WINDOW:return "bootstrap_window"
                restore=max(restore,tail)
        return "allow" if now+bulk+restore+.018 < deadline else "deadline"
