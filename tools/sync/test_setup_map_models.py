"""No-network tests for explicit model setup. Payloads here are synthetic bytes."""
import io,tempfile,unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock,patch
import setup_map_models as m

class FakeResponse(io.BytesIO):
    def __init__(self,data,url="https://example.invalid/model"):
        super().__init__(data);self.url=url
    def geturl(self):return self.url

class SetupModels(unittest.TestCase):
    def test_check_is_read_only_and_no_network(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"absent"
            with patch("setup_map_models.install") as install:
                self.assertEqual(m.main(["--check","--root",str(root)]),2);install.assert_not_called()
            self.assertFalse(root.exists());self.assertEqual(len(m.manifest(root,"all")),10)
    def test_verified_download_skip_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"models"/"example";data=b"synthetic fixture";h=sha256(data).hexdigest();opener=Mock(side_effect=lambda *a,**k:FakeResponse(data))
            self.assertEqual(m.install(p,"https://example.invalid/model",h,opener),"verified");self.assertEqual(p.read_bytes(),data)
            self.assertEqual(m.install(p,"https://example.invalid/model",h,opener),"already-verified");opener.assert_called_once()
            p.write_bytes(b"changed")
            with self.assertRaises(ValueError):m.install(p,"https://example.invalid/model",h,opener)
            self.assertEqual(p.read_bytes(),b"changed");opener.assert_called_once()
    def test_failed_digest_and_insecure_redirect_leave_no_model(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"example";h=sha256(b"good").hexdigest()
            for data,url in [(b"bad","https://example.invalid/model"),(b"good","http://example.invalid/model")]:
                with self.assertRaises(ValueError):m.install(p,"https://example.invalid/model",h,lambda *a,**k:FakeResponse(data,url))
                self.assertFalse(p.exists());self.assertEqual(list(Path(d).glob('.model-*')),[])
    def test_symlink_rejected_before_write(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);real=root/"real";real.mkdir();link=root/"link";link.symlink_to(real,target_is_directory=True)
            with self.assertRaises(ValueError):m.manifest(link,"all")
