"""Portable, synthetic checks: no packaged personal proof and no auto import."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import recovery_assets_0214 as recovery
import supplemental_catalog_0215 as supplemental
import qualitative_palette_0218 as qualitative
import long_ready_0215 as long
import lease_origin_width_0222 as width
import audition_cues_0210 as audition
import native_music_plan_0212 as native
import instrument_lab as instruments
import envelope_wave_012 as envelope
from same_wire_effects_0220 import scope
from profile_paths import DATA_HOME
from pilot_forms import NAMES

class PortablePrivacy(TestCase):
    def test_packaged_personal_proofs_empty(self):
        self.assertEqual(NAMES,())
        self.assertEqual(recovery.APPROVED,{})
        self.assertEqual(supplemental.APPROVED,{})
        self.assertIsNone(supplemental.SOURCE)
        self.assertEqual(supplemental.refresh_locked({}),({},0))
        self.assertIsNone(qualitative.advisory_research_pair({}, {},opt_in=True))
        self.assertFalse(qualitative.snapshot({}, {})["strong_proof"])
        self.assertEqual(qualitative.snapshot({}, {})["status"],"unknown")
        self.assertEqual(envelope.OBSERVED_COOL,frozenset())
        self.assertEqual(scope(("#010201",)*47+("#010102",)*64+("#010201",)*89,("#010201","#010102")),"unobserved_palette")
        for path in (audition.PATH,native.PATH,long.FROZEN):
            self.assertTrue(path.is_relative_to(DATA_HOME))
    def test_missing_optional_files_are_not_authority(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.object(long,"SCOPE",None):
                self.assertEqual(long.registry(root),{})
            self.assertFalse(audition.public(root/"absent.json")["available"])
            with self.assertRaises(ValueError):native.load(root/"absent.json")
            with patch("profile_paths.DATA_HOME",root):
                self.assertIsNone(width.prepared(None,{},uid="a"*64+"-80001",settings_sha="x",direct=True))
    def test_non_flac_requires_exact_explicit_library_root(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();lib=root/"lib";pilot=root/"pilot"
            lib.mkdir();pilot.mkdir();f=lib/"fixture.opus";f.write_bytes(b"synthetic")
            uid="a"*64+"-80001"
            (pilot/"catalog.json").write_text(json.dumps({"Synthetic fixture":{"id":uid,"path":str(f)}}))
            with patch.object(instruments,"_PRIMARY_CONTAINER_ROOT",None):
                self.assertIsNone(instruments.locate_primary("Synthetic fixture",pilot).audio)
            with patch.object(instruments,"_PRIMARY_CONTAINER_ROOT",lib):
                self.assertEqual(instruments.locate_primary("Synthetic fixture",pilot).audio,f)
                self.assertIsNone(instruments.locate("Synthetic fixture",pilot).audio)
