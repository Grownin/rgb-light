"""Experimental exact packed Hamming index for #10, not wired to runtime.
No third-party dependencies. The decision threshold, tie order and refine
function are inherited unchanged from Tracker. Original signature sequence
is packed into bounded blocks of 128-bit lanes; SWAR arithmetic computes all
Hamming distances exactly, never loses a candidate by approximate pruning.
"""
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pilot_sync import Tracker,signatures,WINDOW

BLOCK=8192
WIDTH=16

@dataclass(frozen=True)
class PackedBlock:
    size:int
    value:int

def pack(index,block=BLOCK):
    if type(block) is not int or not 1<=block<=BLOCK:raise ValueError("block")
    seq=islice(iter(index),WINDOW-1,None)
    out=[]
    while xs:=list(islice(seq,block)):
        # Exact signature payload, little endian. 16 bytes per 128-bit lane.
        data=b"".join(x.to_bytes(WIDTH,"little") for x in xs)
        out.append(PackedBlock(len(xs),int.from_bytes(data,"little")))
    return tuple(out)

@lru_cache(maxsize=16)
def _masks(n):
    m1=int.from_bytes(b"\x55"*n*WIDTH,"little")
    m2=int.from_bytes(b"\x33"*n*WIDTH,"little")
    m4=int.from_bytes(b"\x0f"*n*WIDTH,"little")
    merges=tuple((step,int.from_bytes((b"\xff"*(step//8)+b"\x00"*(step//8))*(n*128//(step*2)),"little"))
                 for step in (8,16,32,64))
    return m1,m2,m4,merges

def distances(block,sig):
    n=block.size
    if not 1<=n<=BLOCK or type(sig) is not int or not 0<=sig<1<<128:raise ValueError("signature")
    m1,m2,m4,merges=_masks(n)
    pattern=int.from_bytes(sig.to_bytes(WIDTH,"little")*n,"little")
    x=block.value^pattern
    # Standard bit-parallel popcount; masks prevent carries between lanes.
    x=x-((x>>1)&m1)
    x=(x&m2)+((x>>2)&m2)
    x=(x+(x>>4))&m4
    for step,mask in merges:x=(x&mask)+((x>>step)&mask)
    return x.to_bytes(n*WIDTH,"little")[::WIDTH]

class PackedTracker(Tracker):
    """Prototype only; intentionally same acquire, refine, feed, reset."""
    def __init__(self,reference,half):
        self.reference=reference
        self.phases=[reference,*half]
        self.indexes=[pack(signatures(x)) for x in self.phases]
        self.phase=0
        self.reset()
    def shortlist(self,index,sig,live):
        best=bytearray()
        for b in index:best.extend(distances(b,sig))
        return _select(self,best,live)

def _select(tracker,best,live):
    if not best:return []
    matches=[];d=0
    # bytearray.find searches in native code; ties earliest index. After
    # marking nearby candidates 200 the minimum cannot decrease.
    for attempt in range(4):
        while d<=200:
            k=best.find(bytes((d,)))
            if k>=0:break
            d+=1
        if d>200 or (attempt==0 and d>37):return matches
        matches.append(tracker.refine(live,k+WINDOW,2))
        a=max(0,k-5);b=min(len(best),k+6)
        best[a:b]=b"\xc8"*(b-a)
    return matches

class ByteTracker(Tracker):
    """Alternative exact shortlist optimization retaining baseline indexes."""
    def shortlist(self,index,sig,live):
        best=bytearray((sig^x).bit_count() for x in index)
        del best[:WINDOW-1]
        return _select(self,best,live)
