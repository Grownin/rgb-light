import random
import unittest
from pilot_analyze import Envelope
from pilot_sync import Tracker
from sync_position import AnchorObserver,AnchoredMatcher,anchor_allows,MAX_AGE

UID="a"*64+"-72000"  # 9 seconds at 8 kHz
OWNER=":1.42"
def props(pos,state="Playing",track="/org/mpris/MediaPlayer2/Track/42",rate=1.,length=9000000):
    return {"PlaybackStatus":state,"Position":round(pos*1e6),"Rate":rate,
            "Metadata":{"mpris:trackid":track,"mpris:length":length}}

class Anchors(unittest.TestCase):
    def test_owner_track_pause_seek_rate_stale_end(self):
        o=AnchorObserver()
        a=o.observe(OWNER,UID,props(1),10.)
        self.assertTrue(a.usable(10.2));self.assertAlmostEqual(a.expected(10.2),1.2)
        same=o.observe(OWNER,UID,props(1.16),10.16)
        self.assertEqual(a.epoch,same.epoch)
        ctx={"sync_anchor_epoch":a.epoch,"sync_anchor_uid":UID}
        self.assertTrue(anchor_allows(ctx,same,10.2))
        pause=o.observe(OWNER,UID,props(1.2,"Paused"),10.31)
        self.assertFalse(pause.usable(10.31));self.assertNotEqual(pause.epoch,a.epoch)
        self.assertFalse(anchor_allows(ctx,pause,10.31))
        resume=o.observe(OWNER,UID,props(1.2),10.46)
        self.assertNotEqual(resume.epoch,pause.epoch)
        seek=o.observe(OWNER,UID,props(6.0),10.62)
        self.assertEqual(seek.reason,"seek")
        self.assertFalse(anchor_allows({"sync_anchor_epoch":resume.epoch,"sync_anchor_uid":UID},seek,10.62))
        swapped=o.observe(":1.45",UID,props(6.14),10.76)
        self.assertNotEqual(swapped.epoch,seek.epoch)
        self.assertFalse(swapped.usable(10.76+MAX_AGE+.01))
        bad=o.observe(":1.45",UID,props(6.3,rate=1.5),10.91)
        self.assertFalse(bad.usable(10.91))
        end=o.observe(":1.45",UID,props(8.95),11.05)
        self.assertFalse(end.usable(11.11))
    def test_missing_and_stagnant_position_fail_closed(self):
        o=AnchorObserver()
        frozen=[]
        for i in range(10):
            a=o.observe(OWNER,UID,props(1),10+i*.16)
            frozen.append(a.usable(10+i*.16))
        self.assertTrue(frozen[0]);self.assertEqual(frozen[-4:],[False]*4)
        resumed=o.observe(OWNER,UID,props(1.2),11.61)
        self.assertTrue(resumed.usable(11.61))
        missing=props(1.3);del missing["Position"]
        self.assertFalse(o.observe(OWNER,UID,missing,11.75).usable(11.75))
        self.assertFalse(o.observe(OWNER,UID,props(1.3,length=4000000),11.9).usable(11.9))
        self.assertFalse(o.observe(OWNER,"wrong",props(1.3),12.).usable(12.))
    def test_seek_and_pause_signals_invalidate_even_small_changes(self):
        from music_follow import FollowAnchored
        reader=FollowAnchored.__new__(FollowAnchored)
        reader.observer=AnchorObserver();reader.clock=lambda:10.01;reader.dirty=False
        old=reader.observer.observe(OWNER,UID,props(2.),10.)
        reader.view=("pilot","playing",old)
        ctx={"sync_anchor_epoch":old.epoch,"sync_anchor_uid":UID}
        self.assertFalse(reader.invalidate_signal(":1.99","Seeked"))
        self.assertTrue(anchor_allows(ctx,reader.view[2],10.01))
        self.assertTrue(reader.invalidate_signal(OWNER,"Seeked"))
        self.assertIsNone(reader.view[0]);self.assertFalse(anchor_allows(ctx,reader.view[2],10.01))
        new=reader.observer.observe(OWNER,UID,props(2.05),10.02)
        reader.view=("pilot","playing",new)
        self.assertTrue(reader.invalidate_signal(OWNER,"PropertiesChanged",{"PlaybackStatus":"Paused"}))
        self.assertEqual(reader.view[2].state,"Paused")
        self.assertFalse(anchor_allows({"sync_anchor_epoch":new.epoch,"sync_anchor_uid":UID},reader.view[2],10.03))

    def test_clock_jump_invalidates_epoch(self):
        o=AnchorObserver()
        a=o.observe(OWNER,UID,props(.1),10.)
        b=o.observe(OWNER,UID,props(.2),9.)
        self.assertEqual(b.reason,"clock-gap");self.assertNotEqual(a.epoch,b.epoch)

def fixture():
    rng=random.Random(12)
    pcm=[v for i in range(900) for v in [rng.randint(100,14000)]*80]
    def trace(offset):
        e=Envelope()
        return [e.tick(pcm[j:j+80]) for j in range(offset,len(pcm)-79,80)]
    return pcm,Tracker(trace(0),[trace(o) for o in (20,40,60)])

class Match(unittest.TestCase):
    def test_initial_fingerprint_pause_seek_end_and_no_false_metadata_lock(self):
        pcm,tracker=fixture();matcher=AnchoredMatcher(tracker);observer=AnchorObserver()
        now=100.;anchor=None
        def block(start,idx):
            nonlocal now,anchor
            now+=.04
            end=(start+320)/8000
            if idx%4==0 or anchor is None:anchor=observer.observe(OWNER,UID,props(end+.12),now)
            return matcher.feed([x//2 for x in pcm[start:start+320]],anchor,now),end
        seen=[]
        for i in range(55):
            r,end=block(i*320,i)
            if r.position is not None:
                seen.append(r);self.assertLess(abs(r.position-end),.04)
        self.assertTrue(seen);self.assertTrue(seen[0].reacquired)
        now+=.04;anchor=observer.observe(OWNER,UID,props(2.2,"Paused"),now)
        for _ in range(10):
            now+=.04
            self.assertIsNone(matcher.feed([0]*320,anchor,now).position)
        # Seek within the same verified recording. Fresh fingerprint required,
        # despite a valid MPRIS timestamp and previously trusted identity.
        now+=.04;anchor=observer.observe(OWNER,UID,props(5.0),now)
        result=[]
        for i in range(40):
            r,end=block(40000+i*320,i)
            if r.position is not None:
                result.append((i,r));self.assertLess(abs(r.position-end),.04)
        self.assertTrue(result);self.assertGreaterEqual(result[0][0],19);self.assertLess(result[0][0],34)
        self.assertTrue(result[0][1].reacquired)
        # A fabricated playing clock cannot make silence or unrelated PCM mapped.
        now+=.04;anchor=observer.observe(":1.45",UID,props(3.),now)
        rng=random.Random(999)
        for i in range(60):
            now+=.04
            if i%4==0:anchor=observer.observe(":1.45",UID,props(3+i*.04),now)
            bad=[rng.randint(-10000,10000) for _ in range(320)]
            self.assertIsNone(matcher.feed(bad,anchor,now).position)
    def test_short_dropout_relocks_without_replaying_missed_position(self):
        pcm,tracker=fixture();m=AnchoredMatcher(tracker);o=AnchorObserver()
        now=200.;anchor=None;lastgood=None;recovered=None
        for i in range(140):
            now+=.04;end=(i+1)*.04
            if i%4==0:anchor=o.observe(OWNER,UID,props(end+.12),now)
            data=[0]*320 if 70<=i<76 else [x//2 for x in pcm[i*320:(i+1)*320]]
            r=m.feed(data,anchor,now)
            if 71<=i<76:self.assertIsNone(r.position)
            if r.position is not None:
                self.assertLess(abs(r.position-end),.04)
                if i<70:lastgood=r.position
                if i>=76 and recovered is None:recovered=(i,r.position)
        self.assertIsNotNone(lastgood);self.assertIsNotNone(recovered)
        self.assertLess(recovered[0]-76,32)
        self.assertGreater(recovered[1],lastgood)
