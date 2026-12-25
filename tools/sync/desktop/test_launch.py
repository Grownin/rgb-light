import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import launch
from launch import service_ready


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name, replacement in (
            ("STATE", Path(temp.name)),
            ("window_command", Mock(return_value=["window"])),
            ("service_ready", Mock()),
            ("previous_service_active", Mock(return_value=False)),
        ):
            ctx = patch.object(launch, name, replacement)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_reject_external_service(self):
        launch.service_ready.return_value = True
        with patch.object(launch.sp, "Popen") as spawn:
            with self.assertRaisesRegex(RuntimeError, "Закройте уже запущенную"):
                launch.launch(io.StringIO())
        spawn.assert_not_called()

    def test_reject_previous_version(self):
        launch.previous_service_active.return_value = True
        with patch.object(launch.sp, "Popen") as spawn:
            with self.assertRaisesRegex(RuntimeError, "предыдущую версию"):
                launch.launch(io.StringIO())
        spawn.assert_not_called()

    def test_close_stops_own_server(self):
        launch.service_ready.side_effect = [False, True]
        server = Mock()
        server.poll.return_value = None
        window = Mock()
        window.wait.return_value = 0
        window.poll.return_value = 0
        with patch.object(launch.sp, "Popen", side_effect=[server,window]) as spawn:
            launch.launch(io.StringIO())
        self.assertIn("--no-browser", spawn.call_args_list[0].args[0])
        server.terminate.assert_called_once()
        server.wait.assert_called_once()

    def test_unavailable_window_cleans_up_server(self):
        launch.service_ready.side_effect = [False, True]
        server = Mock()
        server.poll.return_value = None
        with patch.object(launch.sp, "Popen", side_effect=[server, OSError("window")]):
            with self.assertRaises(OSError):
                launch.launch(io.StringIO())
        server.terminate.assert_called_once()

    def test_appearance_only_targets_exact_rgb_window(self):
        window=Mock()
        window.poll.return_value=None
        response=Mock(returncode=0,stdout='[{"class":"local.rgb.LightRelease0224","initialClass":"local.rgb.LightRelease0224","address":"0x42"},{"class":"firefox","initialClass":"firefox","address":"0x43"}]',stderr="")
        ok=Mock(returncode=0,stdout="ok",stderr="")
        with patch.dict(launch.os.environ,{"HYPRLAND_INSTANCE_SIGNATURE":"test"}), patch.object(launch.shutil,"which",return_value="/bin/hyprctl"), patch.object(launch.sp,"run",side_effect=[response]+[ok]*11) as run:
            launch.apply_window_appearance(window,io.StringIO())
        calls=run.call_args_list
        self.assertEqual(len(calls),12)
        self.assertTrue(all("0x42" in str(c.args[0]) and "0x43" not in str(c.args[0]) for c in calls[1:]))
        self.assertTrue(any("opacity_inactive_override" in str(c.args[0]) and 'value = "1"' in str(c.args[0]) for c in calls))

    def test_preview_is_not_live_service(self):
        with patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"preview":true,"device":"ISP-EXAMPLE"}'
            with self.assertRaisesRegex(RuntimeError, "предпросмотра"):
                service_ready()


if __name__ == "__main__":
    unittest.main()
