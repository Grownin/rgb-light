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
        ):
            ctx = patch.object(launch, name, replacement)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_reuse_external_service(self):
        launch.service_ready.return_value = True
        window = Mock()
        window.wait.return_value = 0
        window.poll.return_value = 0
        with patch.object(launch.sp, "Popen", return_value=window) as spawn:
            launch.launch(io.StringIO())
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(spawn.call_args.args[0], ["window"])
        window.terminate.assert_not_called()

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

    def test_preview_is_not_live_service(self):
        with patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"preview":true,"device":"ISP-ABC123"}'
            with self.assertRaisesRegex(RuntimeError, "предпросмотра"):
                service_ready()


if __name__ == "__main__":
    unittest.main()
