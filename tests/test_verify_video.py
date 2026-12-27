import io
import json
from pathlib import Path
import re
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from evidence import inspect_session
from packet_stream import CONFIG, KEYFRAME, Packet, ReplayRing, Session
from packet_observer import save_replay
from stream_session import run_attempt
from test_live_frames import encoded_packets
from test_packet_stream import media
from verify_video import verify_clip


class VideoVerificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def basic_clip(self):
        ring = ReplayRing()
        ring.append(Session(64, 64))
        ring.append(Packet(b"cfg", None))
        ring.append(Packet(b"key", 0, True))
        ring.append(Packet(b"frame", 500_000))
        folder = self.root / "clip"
        save_replay(ring.snapshot(), folder)
        return folder

    def test_integrity_and_tampering(self):
        folder = self.basic_clip()
        self.assertEqual(verify_clip(folder)["packets"], 2)
        (folder / "video.h264").write_bytes(b"cfgkeyframx")
        with self.assertRaises(ValueError):
            verify_clip(folder)

    def test_bad_offsets_and_duration(self):
        folder = self.basic_clip()
        path = folder / "manifest.json"
        original = json.loads(path.read_text())
        for field, value in (("offset", 1), ("keyframe", False), ("device_pts_us", -1)):
            manifest = json.loads(json.dumps(original))
            manifest["packets"][0][field] = value
            path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                verify_clip(folder)
        original["duration_device_us"] = 1
        path.write_text(json.dumps(original))
        with self.assertRaises(ValueError):
            verify_clip(folder)

    def test_integrated_interrupted_real_video(self):
        packets = encoded_packets()
        first = bytes(packets[0])
        starts = list(re.finditer(b"\\x00\\x00\\x00?\\x01", first))
        config = b"".join(first[m.start():starts[i+1].start() if i+1 < len(starts) else len(first)]
                          for i,m in enumerate(starts) if first[m.end()] & 31 in (7,8))
        self.assertTrue(config)
        # Stretch device PTS to exercise the post-event retention window.
        wire = b"h264" + struct.pack(">III", 0x80000000, 64, 64) + media(CONFIG, config)
        for index, packet in enumerate(packets):
            wire += media(index * 1_000_000 | (KEYFRAME if packet.is_keyframe else 0),
                          bytes(packet))
        connection = MagicMock()
        connection.makefile.return_value.__enter__.return_value = io.BytesIO(wire)
        args = SimpleNamespace(out=self.root, seconds=60, max_mib=24, frames=True,
                               event_clips=True, max_event_clips=8, max_frames=120,
                               shadow_task=None, adb="adb", serial="127.0.0.1:7555",
                               server=self.root / "server", fps=15, bitrate=2_000_000, size=1280)
        with patch("stream_session.stream_session") as session:
            session.return_value.__enter__.return_value = connection
            report = run_attempt(args, "trial", 60)
        self.assertFalse(report["completed"])
        self.assertTrue(report["retryable"])
        self.assertEqual(report["events"]["saved"], 1)
        self.assertEqual(verify_clip(Path(report["path"]), decode=True)["decoded_frames"], 10)
        frames = self.root / "frames-trial"
        self.assertFalse(inspect_session(frames)["errors"])
        clip = self.root / "events-trial" / "event-000000"
        result = verify_clip(clip, frames=frames, decode=True)
        self.assertTrue(result["event_link_verified"])
        self.assertGreater(result["decoded_frames"], 0)
        with self.assertRaises(ValueError):
            verify_clip(clip)
        path = clip / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["event"]["frame_sha256"] = "0" * 64
        path.write_text(json.dumps(manifest))
        with self.assertRaises(ValueError):
            verify_clip(clip, frames=frames)
