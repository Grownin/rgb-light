"""Synthetic file/profile tests; no user library, models, playback or BLE."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json,os,subprocess,sys,wave,struct,random
import map_generate as g

class Generate(TestCase):
    def setUp(self):
        self.t=TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.base=Path(self.t.name).resolve();self.lib=self.base/"library";self.lib.mkdir()
        self.profile=self.base/"profile"
        self.source=self.lib/"fixture.flac";wav=self.base/"noise.wav"
        rng=random.Random(8)
        # Nonmusical low amplitude deterministic noise, only a codec/clock fixture.
        with wave.open(str(wav),"wb") as f:
            f.setparams((1,2,8000,0,"NONE","not music"))
            f.writeframes(b"".join(struct.pack("<h",rng.randint(-2000,2000)) for _ in range(16000)))
        subprocess.run(["ffmpeg","-nostdin","-v","error","-i",str(wav),str(self.source)],check=True)
        env=os.environ.copy();env.update(RGB_LIGHT_DATA_DIR=str(self.profile),RGB_LIGHT_LIBRARY_ROOT=str(self.lib),PYTHONDONTWRITEBYTECODE="1")
        self.env=env
    def runcli(self,*args):
        return subprocess.run([sys.executable,"-B",str(Path(g.__file__).resolve()),str(self.source),*args],env=self.env,capture_output=True,text=True,timeout=60)
    def test_dry_run_no_profile_and_b_resume(self):
        before=self.source.read_bytes()
        r=self.runcli("--check","--stage","b");self.assertEqual(r.returncode,0,r.stderr)
        self.assertFalse(self.profile.exists())
        self.assertIn("identity decode only on --run",r.stdout)
        r=self.runcli("--run","--stage","b");self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        row=next(iter(g.catalog(self.profile).values()));uid=row["id"]
        path=g.paths(self.profile,uid)["b"];stamp=path.stat().st_mtime_ns;data=path.read_bytes()
        self.assertEqual(g.state(self.profile,uid),dict(b="ready",c="missing",light="missing"))
        r=self.runcli("--run","--stage","b");self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertEqual(path.stat().st_mtime_ns,stamp);self.assertEqual(path.read_bytes(),data)
        self.assertEqual(self.source.read_bytes(),before)
        self.assertEqual(len(g.catalog(self.profile)),1)
    def test_ineligible_and_missing_model_preflight(self):
        r=self.runcli("--check","--stage","all");self.assertEqual(r.returncode,2)
        self.assertFalse(self.profile.exists())
        self.assertIn('"ready": false',r.stdout)
        link=self.lib/"symlink.flac";link.symlink_to(self.source)
        with self.assertRaises(ValueError):g.inputs([link],self.lib)
        self.assertEqual(g.inputs([self.lib],self.lib),(self.source,))
        with self.assertRaises(ValueError):g.inputs([self.base],self.lib)
    def test_invalid_existing_map_not_replaced(self):
        self.assertEqual(self.runcli("--run","--stage","b").returncode,0)
        uid=next(iter(g.catalog(self.profile).values()))["id"]
        dest=g.paths(self.profile,uid)["b"];dest.write_bytes(b"broken")
        r=self.runcli("--run","--stage","b");self.assertEqual(r.returncode,1)
        self.assertEqual(dest.read_bytes(),b"broken")
        self.assertIn("invalid/conflicting",r.stdout)
    def test_collision_semantics(self):
        uid="a"*64+"-16000";tags={"artist":"Synthetic","title":"Fixture"}
        n,row=g.name_for({},uid,self.source,tags)
        duplicate=self.lib/"duplicate.flac";duplicate.write_bytes(self.source.read_bytes())
        with self.assertRaises(ValueError):g.name_for({n:row},uid,duplicate,tags)
        with self.assertRaises(ValueError):g.name_for({n:row},"b"*64+"-16000",self.source,tags)
        other=self.lib/"other.flac";other.write_bytes(b"fixture")
        name,_=g.name_for({n:row},"b"*64+"-16000",other,tags)
        self.assertTrue(name.endswith("b"*64+"-16000"))

    def test_watchdog_and_output_symlink(self):
        import time
        start=time.monotonic()
        with g.decoder([sys.executable,"-c","import time; time.sleep(10)"],timeout=.15) as proc:
            self.assertEqual(proc.stdout.read(),b"")
            self.assertNotEqual(proc.wait(),0)
        self.assertLess(time.monotonic()-start,3)
        outside=self.base/"untouched";outside.mkdir()
        self.profile.mkdir();(self.profile/"neural").symlink_to(outside,target_is_directory=True)
        src=self.base/"candidate";src.write_bytes(b"x")
        with self.assertRaises(ValueError):g.publish(src,self.profile/"neural"/"maps"/"candidate")
        self.assertEqual(list(outside.iterdir()),[])
        with self.assertRaises(ValueError):g.safe_profile(self.profile,self.lib)
