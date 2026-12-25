"""Offline numerical and isolated-file contracts. No real audio or hardware."""
from argparse import Namespace
from copy import deepcopy
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase,skipUnless
from unittest.mock import patch
import zlib

import primary_analysis as a
import primary_analysis_cli as cli
from instrument_lab import Song,file_digest

SCIENCE=all(importlib.util.find_spec(x) is not None for x in ("numpy","scipy","soundfile"))


def map_body(uid,duration=2.):
    end=round(100*duration)
    return dict(id=uid,analyzer_version="neural-1",duration=duration,beats=[10,40,70,100],
             downbeats=[10,100],segments=[[0,40,"intro"],[40,40,"solo"],[43,80,"verse"],[78,end,"chorus"]],
             mix=dict.fromkeys(a.DRUMS,[20,42,84]),drums=dict.fromkeys(a.DRUMS,[21,40,172]))


class DiagnosticTests(TestCase):
    def test_legacy_diagnostics_never_fix_timelines_or_invent_raw(self):
        m=map_body("a"*64+"-16000")
        old=deepcopy(m)
        d=a.rhythm_diagnostics(m)
        self.assertEqual(m,old)
        self.assertEqual(d["degenerate_sections"],[1])
        self.assertEqual(d["gaps_ticks"],[[40,43]])
        self.assertEqual(d["overlaps_ticks"],[[78,80]])
        self.assertEqual(d["beats_ticks"],m["beats"])
        self.assertIsNone(d["raw_activations"])
        self.assertEqual(d["percussion"]["snare"]["agreed_ticks"],[[20,21],[42,40]])
        self.assertEqual(d["percussion"]["snare"]["mix_only_ticks"],[84])
        self.assertEqual(d["percussion"]["snare"]["drums_only_ticks"],[172])

    def test_scoring_preserves_abstention_and_exact_error(self):
        p=a.score_presence([True,True,False,None],[True,None,True,False])
        self.assertEqual((p["precision"],p["recall"],p["f1"],p["abstained"]),(.5,.5,.5,1))
        f=a.score_f0([220.,220.,220.,None],[221.17,440.,None,500.])
        self.assertEqual((f["known"],f["measured"],f["within_50_cent"],f["octave_error_candidates"]),(3,2,1,1))
        self.assertEqual(f["success_all_annotated"],1/3)
        e=a.score_onsets([a.RATE,2*a.RATE],[a.RATE+a.RATE//10,3*a.RATE])
        self.assertEqual((e["matches"],e["missed"],e["false_positives"],e["median_abs_error_ms"]),(1,1,1,100.))


@skipUnless(SCIENCE,"offline analysis uses the existing neural science environment")
class SignalTests(TestCase):
    @staticmethod
    def signal(hz=220.,n=a.RATE):
        import numpy as np
        return .18*np.sin(2*np.pi*hz*np.arange(n)/a.RATE)

    @staticmethod
    def analyze(x,left="mix",**kwargs):
        return a.analyze_source(lambda i,n:x[i:i+n],len(x),role=left,**kwargs)

    def test_stereo_distinguishes_pan_width_correlation_and_silence(self):
        import numpy as np
        x=self.signal()
        null=np.zeros_like(x)
        for right,expect,status in (
                (x,(0,0,1),"near-dual-mono"),(-x,(0,1,-1),"stereo-variable"),
                (null,(-1,.5,None),"stereo-variable")):
            r=self.analyze(np.column_stack((x,right))).public
            v=a.unpack_table(r["stereo"],len(x),a.stereo_columns(True),a.HOP)
            self.assertEqual(r["summary"]["stereo_kind"],status)
            for k,w in enumerate(expect):
                if w is None:self.assertTrue(np.isnan(v[:,k]).all())
                else:np.testing.assert_allclose(v[:,k],w,atol=.001)
        z=self.analyze(np.zeros((a.HOP+17,2))).public
        self.assertEqual(z["stereo"]["rows"],2)
        self.assertTrue(np.isnan(a.unpack_table(z["stereo"],a.HOP+17,a.stereo_columns(True),a.HOP)).all())
        self.assertIsNone(z["summary"]["rms_dbfs"])

    def test_band_and_past_only_stabilization(self):
        import numpy as np
        low=self.signal(100);high=self.signal(3000)
        x=np.column_stack((low,high))
        r=self.analyze(x).public
        fields=a.stereo_columns(True)
        v=a.unpack_table(r["stereo"],len(x),fields,a.HOP)
        key=[q[0] for q in fields].index
        self.assertLess(float(np.nanmedian(v[:,key("low_pan")])),-.95)
        self.assertGreater(float(np.nanmedian(v[:,key("high_pan")])),.95)
        flip=x.copy();flip[a.HOP*12:]=flip[a.HOP*12:,::-1]
        f=self.analyze(flip).public
        w=a.unpack_table(f["stereo"],len(x),fields,a.HOP)
        np.testing.assert_equal(v[:12],w[:12])
        self.assertLess(w[12,key("low_pan_causal400ms")],-.5)
        self.assertGreater(w[12,key("low_pan")],.95)

    def test_activity_delays_confirmation_and_does_not_estimate_snr(self):
        import numpy as np
        tone=self.signal(n=a.RATE*2)
        x=np.column_stack((tone,tone))
        x[:10*a.HOP]=0;x[30*a.HOP:]=0
        mix=self.analyze(x);stem=self.analyze(.5*x,"bass",mix_power=mix.power).public
        span=stem["activity_spans"][0]
        self.assertEqual(span,dict(start_sample=10*a.HOP,end_sample=30*a.HOP,
                     entry_confirmed_sample=15*a.HOP,exit_confirmed_sample=42*a.HOP,eof=False))
        self.assertIsNone(stem["summary"]["presence_probability"])
        self.assertIsNone(stem["summary"]["true_snr_db"])
        v=a.unpack_table(stem["dynamics"],len(x),a.LEVEL_COLUMNS,a.HOP)
        self.assertAlmostEqual(float(np.nanmedian(v[10:30,2])),-6.0,places=1)
        self.assertTrue(np.isnan(v[:10,0]).all())

    def test_pitch_grid_stable_across_chunks_and_local_antiphase_unknown(self):
        import numpy as np
        n=7*a.RATE
        x=self.signal(n=n)
        pos=np.column_stack((x,x))
        bad=np.column_stack((x,-x))
        def dummy(y):
            count=max(0,1+(len(y)-a.PITCH_FRAME)//a.PITCH_HOP)
            return np.full(count,220.),np.ones(count,dtype=bool),np.full(count,.99)
        for p,expected in ((pos,"supported"),(bad,"unknown")):
            s=self.analyze(p)
            out=a.analyze_pitch(lambda i,k:p[i:i+k],n,s.power,s.power,method=dummy)
            self.assertEqual(out["stats"]["status"],expected)
            tab=a.unpack_table(out["data"],n,a.PITCH_COLUMNS,a.PITCH_BIN)
            self.assertEqual(tab.shape[0],70)
            if expected=="supported":
                self.assertEqual(tab[58,0],220.)
                self.assertEqual(tab[61,0],220.)
            else:self.assertTrue(np.isnan(tab[:,0]).all())
        hz=np.full(31,220.);hz[15]=440.
        yes,count=a._reliable_pitch(hz,np.ones(31,dtype=bool),np.ones(31),np.ones(31,dtype=bool))
        self.assertEqual(count,1)
        self.assertFalse(yes[15])
        self.assertTrue(yes[16])

    def test_sparse_pitch_bins_remain_diagnostics_and_emit_no_track_summary(self):
        import numpy as np
        x=self.signal(n=2*a.RATE)
        y=np.column_stack((x,x))
        s=self.analyze(y)
        def in_short_spot(waveform):
            n=max(0,1+(len(waveform)-a.PITCH_FRAME)//a.PITCH_HOP)
            q=np.zeros(n)
            q[20:40]=.98
            return np.full(n,220.),q>.80,q
        r=a.analyze_pitch(lambda i,k:y[i:i+k],len(y),s.power,s.power,method=in_short_spot)
        self.assertEqual(r["stats"]["status"],"sparse")
        self.assertTrue(0<r["stats"]["reliable_bins"]<5)
        self.assertIsNone(r["stats"]["median_hz"])
        self.assertIsNone(r["stats"]["range_p10_p90_hz"])
        self.assertEqual(r["stats"]["trend"],"unknown")
        raw=a.unpack_table(r["data"],len(y),a.PITCH_COLUMNS,a.PITCH_BIN)
        self.assertTrue(np.isfinite(raw[:,0]).any())
        self.assertTrue(np.isnan(raw[:,3:]).all())
        legacy=cli.public_pitch({"status":"supported","stats":r["stats"]|{"median_hz":371.97}},"primary-analysis-1")
        self.assertEqual(legacy["status"],"legacy-any-bin")
        self.assertIsNone(legacy["stats"]["median_hz"])

    def test_explicit_guitar_repeated_phrase_not_single_sustain_or_other(self):
        import numpy as np
        phrase=np.concatenate([self.signal(hz,n=round(.4*a.RATE)) for hz in (164.814,195.998,220.,246.942)])
        tone=np.tile(phrase,4)
        for x,repeat in ((tone,True),(self.signal(n=len(tone)),False)):
            y=np.column_stack((x,x))
            r=self.analyze(y,"guitar")
            info=a.guitar_signature(lambda i,n:y[i:i+n],len(y),"guitar",r.power,r.power)
            self.assertEqual(bool(info["recurrence"]),repeat)
            for mark in info["recurrence"]:
                self.assertLess(mark["reference_start_sample"],mark["start_sample"])
                self.assertEqual(mark["evidence_ready_sample"],mark["end_sample"])
            with self.assertRaises(ValueError):
                a.guitar_signature(lambda i,n:y[i:i+n],len(y),"other",r.power,r.power)

    def test_activation_passthrough_exact_identity_and_bounded_clock(self):
        import numpy as np
        uid="a"*64+"-8000";n=a.RATE
        r=dict(source="mix",rate=100,labels=list(a.DRUMS),model="fixture",version="1",
               domain="probability",weights_sha256=None,rows=[[.125,.5,1.,0.,.75]]*100,
               missing_keys=[],unexpected_keys=["fixture.extra"])
        m=dict(schema=1,uid=uid,streams=[r])
        o=a.activation_table(m,uid,n)
        raw=a.validate_table(o[0]["table"],n,tuple((c,1) for c in a.DRUMS),a.RATE//100,floating=True)
        np.testing.assert_equal(np.frombuffer(raw,dtype="<f4").reshape(-1,5),r["rows"])
        self.assertEqual(o[0]["unexpected_keys"],["fixture.extra"])
        with self.assertRaises(ValueError):a.activation_table(m,uid,n-2*a.RATE//100)


@skipUnless(SCIENCE and os.environ.get("RGB_PRIMARY_FIXTURES")=="1","explicit isolated synthetic file test")
class FileFixture(TestCase):
    def test_exact_single_recording_cli_pipeline_and_immutable_result(self):
        import numpy as np
        import soundfile as sf
        self.assertEqual(cli.WORK.resolve(),cli.WORK)
        self.assertTrue(cli.WORK.is_dir())
        with TemporaryDirectory(prefix="primary-test-",dir=cli.WORK) as tmp:
            top=Path(tmp);src=top/"exact.flac";wave=top/"exact.wav";stems=top/"provided"
            stems.mkdir()
            x=np.rint(8192*np.sin(2*np.pi*220*np.arange(a.RATE*2)/a.RATE)).astype(np.int16)
            y=np.column_stack((x,x))
            sf.write(src,y,a.RATE,"PCM_16")
            sf.write(wave,y,a.RATE,"PCM_16")
            sf.write(stems/"other.wav",y,a.RATE,"PCM_16")
            native=subprocess.check_output(cli.ff(src)+["-f","s32le","-"],timeout=15)
            uid=hashlib.sha256(native).hexdigest()+"-16000"
            song=Song("Explicit synthetic fixture",uid,2000,top/"B",top/"C",top/"L",src)
            song.b.write_bytes(b"synthetic B fixture")
            song.c.write_bytes(zlib.compress(json.dumps(map_body(uid)).encode()))
            song.light.write_bytes(b"synthetic compact fixture")
            args=Namespace(track=song.name,mix=wave,stem_dir=stems,manifest=None,
                model="declared synthetic stem",model_version="1",weights_sha256="a"*64,
                complete_partition=False,no_pitch=True,activations=None,variant="fixture-test")
            with (patch.object(cli,"locate",return_value=song),patch.object(cli,"STORE",top/"outputs")):
                body,_=cli.analyze_song(args)
                self.assertEqual(body["guitar"]["status"],"unknown")
                self.assertIsNone(body["guitar"]["presence_probability"])
                self.assertEqual(body["pitch"]["status"],"unknown")
                self.assertEqual(body["timebase"]["frames"],2*a.RATE)
                self.assertEqual(body["sources"]["other"]["provenance"]["wav_sha256"],
                                 file_digest(stems/"other.wav",cli.MAX_WAV))
                self.assertEqual(body["sources"]["mix"]["provenance"]["supplied_mix_check"]["max_abs_error"],0.)
                out=cli.publish(body,song);before=out.stat();encoded=out.read_bytes()
                self.assertEqual(cli.read_result(song.name,args.variant)[0],"ready")
                self.assertEqual(cli.publish(body|{"timings":{"recheck_s":1}},song).stat().st_ino,before.st_ino)
                changed=deepcopy(body);changed["alignment"]["status"]="changed"
                with self.assertRaises(FileExistsError):cli.publish(changed,song)
                self.assertEqual(out.read_bytes(),encoded)
                self.assertEqual(out.stat().st_mtime_ns,before.st_mtime_ns)
                song.b.write_bytes(b"B fixture changed")
                self.assertEqual(cli.read_result(song.name,args.variant)[0],"stale")
