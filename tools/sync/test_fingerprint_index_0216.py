import unittest,random
from pilot_sync import Tracker,signatures,WINDOW
from fingerprint_index_0216 import PackedTracker,ByteTracker,pack,distances
class IndexTests(unittest.TestCase):
    def test_exact_distance_lanes(self):
        rng=random.Random(164)
        for n in (1,2,13,8192,8201):
            xs=[0]*127+[rng.getrandbits(128) for _ in range(n)]
            for s in (0,1,(1<<128)-1,rng.getrandbits(128)):
                got=b"".join(distances(b,s) for b in pack(xs))
                self.assertEqual(list(got),[(v^s).bit_count() for v in xs[127:]])
    def test_shortlist_and_acquire_ambiguous(self):
        rng=random.Random(6721)
        motif=[rng.randrange(1000) for _ in range(128)]
        mixed=[rng.randrange(1000) for _ in range(3200)]
        mixed[510:638]=motif;mixed[1600:1728]=motif
        half=[[x+i for x in mixed] for i in range(1,4)]
        # Exact repeated ambiguous motif must remain HOLD as on baseline;
        # near-repeat or zero evidence also must match exact selection.
        old=Tracker(mixed,half)
        for cls in (PackedTracker,ByteTracker):
            ob=cls(mixed,half)
            self.assertIsNone(old.acquire(motif))
            self.assertIsNone(ob.acquire(motif))
            for live in ([0]*128,[20]*128,motif,[rng.randrange(1000) for _ in range(128)],mixed[2750:2878]):
                p=old.acquire(live);q=ob.acquire(live)
                self.assertEqual((p,old.phase if p is not None else None,old.confidence if p is not None else None),
                                 (q,ob.phase if q is not None else None,ob.confidence if q is not None else None))
    def test_tiny_index_and_ties(self):
        for n in (127,128,129,130,131):
            xs=[30]*n;live=[30]*128;sig=list(signatures(live))[-1]
            old=Tracker(xs,[]);ob=PackedTracker(xs,[])
            self.assertEqual(old.shortlist(old.indexes[0],sig,live),ob.shortlist(ob.indexes[0],sig,live))
if __name__=="__main__":unittest.main()
