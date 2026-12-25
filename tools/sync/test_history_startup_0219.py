"""Independent diagnostic startup choice; no app/player/BLE."""
from unittest import TestCase
from unittest.mock import patch,Mock
from tempfile import TemporaryDirectory
from pathlib import Path
import engine,history_pref_0219 as pref
from music_visuals import DEFAULTS,settings
from native_music_plan_0212 import normalize_settings

class StartupHistory(TestCase):
    def test_diagnostic_only_startup_and_stop_only(self):
        link=Mock();s=engine.Sync(link)
        self.assertTrue(s.state()["settings"]["history_ack_recording"])
        self.assertFalse(s.state()["settings"]["persistent_ack_timing"])
        self.assertNotIn("history_ack_recording",DEFAULTS)
        self.assertNotIn("history_ack_recording",normalize_settings(s.state()["settings"]))
        with self.assertRaises(ValueError):settings({"history_ack_recording":"true"})
        s.command("settings",3,options={"history_ack_recording":False})
        self.assertFalse(s.state()["settings"]["history_ack_recording"])
        for mode in ("music","cinema","classic"):
            s.update(mode=mode)
            with self.assertRaises(ValueError):s.command("settings",3,options={"history_ack_recording":True})
        self.assertFalse(s.state()["settings"]["persistent_ack_timing"])
        link.api.assert_not_called()
    def test_pref_default_disable_reopen_and_invalid_off(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"history.json"
            self.assertTrue(pref.load(path))
            pref.save(False,path);self.assertFalse(pref.load(path))
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            pref.save(True,path);self.assertTrue(pref.load(path))
            path.write_text('{"enabled":true,"bad":true}');self.assertFalse(pref.load(path))
            path.unlink();target=Path(tmp)/"target";target.write_text('{"enabled":true}')
            path.symlink_to(target);self.assertFalse(pref.load(path))
            with self.assertRaises(OSError):pref.save(False,path)
            self.assertEqual(target.read_text(),'{"enabled":true}')
    def test_real_proxy_instance_no_device_requests_and_independent_hooks(self):
        proxy=engine.Proxy(8738)
        with patch.object(proxy,"api") as api,patch("history_pref_0219.load",return_value=False) as load,patch("history_pref_0219.save") as save,patch("engine.load_bench",return_value={}):
            s=engine.Sync(proxy);load.assert_called_once()
            self.assertFalse(s.state()["settings"]["history_ack_recording"])
            s.command("settings",3,options={"history_ack_recording":True})
            save.assert_called_once_with(True)
            self.assertFalse(s.state()["settings"]["persistent_ack_timing"])
            # Patch collectors and producer; no actual device, settings, disk or telemetry journal activity.
            s.telemetry=Mock();proxy.transport_identity="a"*64
            with patch("historical_ack_0219.HistoricalAckTiming") as new,patch("passive_timing_0214.PassiveTiming") as old,patch.object(s,"_run_c_music",return_value=None):
                s.run_music(Mock())
                new.assert_called_once_with("a"*64);old.assert_not_called()
            with patch("history_pref_0219.save",side_effect=OSError("read-only")):
                with self.assertRaises(ValueError):s.command("settings",3,options={"history_ack_recording":False})
                self.assertFalse(s.state()["settings"]["history_ack_recording"])
            api.assert_not_called()
