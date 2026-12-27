import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import subprocess

from stream_session import connect_ready, remove_owned_forward, server_args, stream_session
from packet_observer import observe_connection
from packet_stream import ReplayRing


class StreamSessionTests(unittest.TestCase):
    def test_read_only_command(self):
        args = server_args("adb", "127.0.0.1:7555", "/data/local/tmp/test.jar", "12345678",
                           fps=15, bitrate=2_000_000, size=1280)
        self.assertEqual(args[:4], ["adb", "-s", "127.0.0.1:7555", "shell"])
        for option in ("4.0", "scid=12345678", "audio=false", "control=false",
                       "tunnel_forward=true", "send_device_meta=false"):
            self.assertIn(option, args)
        with self.assertRaises(ValueError):
            server_args("adb", "x", "x", "x", fps=60, bitrate=2_000_000, size=1280)

    def test_ready_socket_not_reopened(self):
        process = MagicMock()
        process.poll.return_value = None
        first, second = MagicMock(), MagicMock()
        first.recv.return_value = b""
        second.recv.return_value = b"\0"
        with patch("stream_session.socket.create_connection", side_effect=[first, second]), patch("stream_session.time.sleep"):
            self.assertIs(connect_ready(1234, process), second)
        first.close.assert_called_once()
        second.close.assert_not_called()

    def test_cleanup_does_not_remove_foreign_forward(self):
        with patch("stream_session.adb_run", return_value=b"other tcp:1234 localabstract:scrcpy_a\n") as adb:
            remove_owned_forward("adb", "127.0.0.1:7555", 1234, "localabstract:scrcpy_a")
            adb.assert_called_once_with("adb", "forward", "--list")

    def test_cleanup_when_consumer_raises(self):
        with tempfile.TemporaryDirectory() as temp:
            server = Path(temp) / "scrcpy-server"
            server.write_bytes(b"test")
            process, conn = MagicMock(), MagicMock()
            process.poll.return_value = None
            with patch("stream_session.select_serial", return_value="127.0.0.1:7555"), \
                 patch("stream_session.secrets.randbelow", return_value=0), \
                 patch("stream_session.adb_run", side_effect=[b"", b"1234", b"127.0.0.1:7555 tcp:1234 localabstract:scrcpy_00000001\n", b"", b""]) as adb, \
                 patch("stream_session.subprocess.Popen", return_value=process), \
                 patch("stream_session.connect_ready", return_value=conn):
                with self.assertRaisesRegex(RuntimeError, "consumer"):
                    with stream_session("adb", "127.0.0.1:7555", server, Path(temp) / "server.log"):
                        raise RuntimeError("consumer")
            conn.close.assert_called_once()
            process.terminate.assert_called_once()
            adb.assert_any_call("adb", "-s", "127.0.0.1:7555", "forward", "--remove", "tcp:1234")
            adb.assert_any_call("adb", "-s", "127.0.0.1:7555", "shell", "rm", "-f", "/data/local/tmp/sbai-00000001.jar")

    def test_failed_forward_still_cleans_own_file(self):
        with tempfile.TemporaryDirectory() as temp:
            server = Path(temp) / "server"
            server.write_bytes(b"test")
            with patch("stream_session.select_serial", return_value="127.0.0.1:7555"), \
                 patch("stream_session.adb_run", side_effect=[b"", subprocess.CalledProcessError(1, "adb"), b""]) as adb, \
                 patch("stream_session.subprocess.Popen") as launch:
                with self.assertRaises(subprocess.CalledProcessError):
                    with stream_session("adb", "127.0.0.1:7555", server, Path(temp) / "log"):
                        self.fail("unexpected startup")
            self.assertEqual(adb.call_args.args[3:6], ("shell", "rm", "-f"))
            launch.assert_not_called()

    def test_consumed_dummy_does_not_require_second_dummy(self):
        conn = MagicMock()
        conn.makefile.return_value.__enter__.return_value = io.BytesIO(b"h264")
        with self.assertRaises(EOFError):
            observe_connection(conn, ReplayRing(), 1, dummy_consumed=True)
