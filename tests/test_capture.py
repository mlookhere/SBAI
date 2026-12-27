import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zlib

from capture import canonical_serial, capture, png_size, select_serial


def chunk(kind, body=b""):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


PNG = (b"\x89PNG\r\n\x1a\n"
       + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(b"\0\0\0\0"))
       + chunk(b"IEND"))


class CaptureTests(unittest.TestCase):
    def test_serial(self):
        self.assertEqual(canonical_serial("localhost:7555"), "127.0.0.1:7555")
        for value in ("phone", "192.168.1.1:5555", "localhost:0", "localhost:65536"):
            with self.assertRaises(ValueError):
                canonical_serial(value)

    def test_online_alias(self):
        with patch("capture.adb_run", return_value=b"List of devices attached\nlocalhost:7555 device\n"):
            self.assertEqual(select_serial("adb", "127.0.0.1:7555"), "localhost:7555")

    def test_offline(self):
        with patch("capture.adb_run", return_value=b"127.0.0.1:7555 offline\n"):
            with self.assertRaises(ValueError):
                select_serial("adb", "127.0.0.1:7555")

    def test_png(self):
        self.assertEqual(png_size(PNG), (1, 1))
        for bad in (b"error", PNG[:-1], PNG[:-5] + b"X" + PNG[-4:], PNG + b"x"):
            with self.assertRaises(ValueError):
                png_size(bad)

    def test_capture_is_scoped_and_records_metadata(self):
        with tempfile.TemporaryDirectory() as temp, patch("capture.adb_run", return_value=PNG) as run:
            record = capture("adb", "127.0.0.1:7555", Path(temp), 0)
            run.assert_called_once_with("adb", "-s", "127.0.0.1:7555", "exec-out", "screencap", "-p")
            self.assertEqual(record["width"], 1)
            self.assertEqual((Path(temp) / record["image"]).read_bytes(), PNG)
            self.assertTrue((Path(temp) / "000000.json").is_file())


if __name__ == "__main__":
    unittest.main()
