import json
from pathlib import Path
import tempfile
import unittest

from video_buffer import completed_segments, preserve, recording_command


class VideoBufferTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.playlist = self.root / "replay.m3u8"
        self.playlist.write_text("#EXTM3U\n#EXTINF:5.0,\nsegment-000001.ts\n"
                                 "#EXTINF:5.0,\nsegment-000002.ts\n", encoding="utf-8")
        for index in (1, 2):
            (self.root / f"segment-{index:06d}.ts").write_bytes(bytes([index]))

    def test_command_uses_local_stream_and_copy(self):
        command = recording_command("ffmpeg", 27183, self.root)
        self.assertIn("tcp://127.0.0.1:27183", command)
        self.assertEqual(command[command.index("-c:v") + 1], "copy")
        self.assertIn("delete_segments+temp_file", command)
        self.assertIn("-an", command)

    def test_config_bounds(self):
        for kwargs in ({"fps": 0}, {"segments": 61}, {"duration": 0}):
            with self.assertRaises(ValueError):
                recording_command("ffmpeg", 27183, self.root, **kwargs)

    def test_preserve_recent(self):
        dest = self.root / "saved"
        result = preserve(self.playlist, dest, seconds=4)
        self.assertEqual(result["duration_nominal_s"], 5)
        self.assertTrue(result["window_complete"])
        self.assertEqual(len(result["segments"]), 1)
        self.assertEqual((dest / "segment-000002.ts").read_bytes(), b"\x02")
        self.assertEqual(json.loads((dest / "manifest.json").read_text()), result)
        self.assertEqual(completed_segments(dest / "replay.m3u8"), [("segment-000002.ts", 5)])

    def test_short_history_is_explicit(self):
        result = preserve(self.playlist, self.root / "saved", seconds=20)
        self.assertFalse(result["window_complete"])
        self.assertEqual(result["duration_nominal_s"], 10)

    def test_reject_unsafe_playlist(self):
        self.playlist.write_text("#EXTM3U\n#EXTINF:5,\n../secret.ts\n")
        with self.assertRaises(ValueError):
            completed_segments(self.playlist)

    def test_evicted_segment_leaves_no_partial_clip(self):
        (self.root / "segment-000001.ts").unlink()
        with self.assertRaises(FileNotFoundError):
            preserve(self.playlist, self.root / "saved", seconds=10)
        self.assertFalse((self.root / "saved").exists())
        self.assertEqual(list(self.root.glob(".partial-*")), [])

    def test_does_not_replace_existing_clip(self):
        dest = self.root / "saved"
        preserve(self.playlist, dest, seconds=5)
        with self.assertRaises(FileExistsError):
            preserve(self.playlist, dest, seconds=5)
