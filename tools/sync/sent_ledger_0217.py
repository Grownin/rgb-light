"""Bounded per-epoch ACK ledger; no LRU replay of already acknowledged cues."""
class EpochSentLedger:
    def __init__(self,limit=8192):
        if type(limit) is not int or not 1<=limit<=8192:raise ValueError("ledger limit")
        self.limit=limit;self.epoch=None;self._keys=set()
    def reset(self,epoch):
        if epoch!=self.epoch:
            self._keys.clear();self.epoch=epoch
    def may_send(self,key):
        return self.epoch is not None and len(self._keys)<self.limit and key not in self._keys
    def add(self,key):
        if self.may_send(key):
            self._keys.add(key);return True
        return False
    def __len__(self):return len(self._keys)
    def __contains__(self,key):return key in self._keys
