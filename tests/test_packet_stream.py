import io
import json
from pathlib import Path
import struct
import tempfile
import unittest

from packet_stream import (CONFIG, KEYFRAME, MAX_PACKET_BYTES, Packet, ReplayRing,
                           Session, handshake, read_packet)
from packet_observer import save_replay


def media(pts, payload=b"frame"):
    return struct.pack(">QI", pts, len(payload)) + payload


class PacketTests(unittest.TestCase):
    def test_handshake_and_packets(self):
        stream = io.BytesIO(b"\0h264" + struct.pack(">III", 0x80000000, 720, 1280)
                            + media(CONFIG, b"config") + media(KEYFRAME | 123456)
                            + media(234567))
        handshake(stream)
        self.assertEqual(read_packet(stream), Session(720, 1280))
        self.assertEqual(read_packet(stream), Packet(b"config", None))
        self.assertEqual(read_packet(stream), Packet(b"frame", 123456, True))
        self.assertEqual(read_packet(stream), Packet(b"frame", 234567))
        self.assertIsNone(read_packet(stream))

    def test_truncation_and_invalid_length(self):
        for payload in (b"\0", media(0)[:-1]):
            with self.assertRaises(EOFError):
                read_packet(io.BytesIO(payload))
        with self.assertRaises(ValueError):
            read_packet(io.BytesIO(struct.pack(">QI", 0, MAX_PACKET_BYTES + 1)))

    def test_wrong_codec(self):
        with self.assertRaises(ValueError):
            handshake(io.BytesIO(b"\0h265"))

    def test_invalid_session(self):
        with self.assertRaises(ValueError):
            read_packet(io.BytesIO(struct.pack(">III", 0x80000000, 0, 1280)))


class RingTests(unittest.TestCase):
    def ring(self, **kwargs):
        ring = ReplayRing(**kwargs)
        ring.append(Session(720, 1280))
        ring.append(Packet(b"cfg", None))
        return ring

    def test_waits_for_keyframe(self):
        ring = self.ring()
        ring.append(Packet(b"x", 0))
        with self.assertRaises(ValueError):
            ring.snapshot()
        ring.append(Packet(b"k", 1, True))
        self.assertEqual(ring.snapshot().packets[0].payload, b"k")

    def test_device_time_and_window(self):
        ring = self.ring(seconds=2)
        for pts, key in [(0, True), (500_000, False), (2_000_000, True),
                         (2_500_000, False), (3_000_000, True)]:
            ring.append(Packet(b"x", pts, key))
        replay = ring.snapshot()
        self.assertEqual(replay.packets[0].pts_us, 2_000_000)
        self.assertEqual(replay.duration_us, 1_000_000)

    def test_byte_limit_drops_whole_gop(self):
        ring = self.ring(max_bytes=8)
        ring.append(Packet(b"abc", 0, True))
        ring.append(Packet(b"def", 1))
        with self.assertRaises(ValueError):
            ring.snapshot()
        ring.append(Packet(b"z", 2))
        ring.append(Packet(b"k", 3, True))
        self.assertEqual(len(ring.snapshot().packets), 1)

    def test_packet_limit(self):
        ring = self.ring(max_packets=2)
        for pts in range(3):
            ring.append(Packet(b"k", pts, True))
        self.assertEqual(len(ring.snapshot().packets), 2)

    def test_rotation_and_config_reset(self):
        ring = self.ring()
        ring.append(Packet(b"k", 0, True))
        ring.append(Session(1280, 720))
        with self.assertRaises(ValueError):
            ring.snapshot()
        ring.append(Packet(b"cfg", None))
        ring.append(Packet(b"k", 0, True))
        ring.append(Packet(b"new", None))
        with self.assertRaises(ValueError):
            ring.snapshot()

    def test_timestamp_regression(self):
        ring = self.ring()
        ring.append(Packet(b"k", 10, True))
        with self.assertRaises(ValueError):
            ring.append(Packet(b"x", 9))
        with self.assertRaises(ValueError):
            ring.snapshot()

    def test_preserve_offsets_and_original_pts(self):
        ring = self.ring()
        ring.append(Packet(b"key", 1_234_567, True))
        ring.append(Packet(b"frame", 1_400_000))
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "clip"
            manifest = save_replay(ring.snapshot(), dest)
            self.assertEqual((dest / "video.h264").read_bytes(), b"cfgkeyframe")
            self.assertEqual(manifest["packets"][0]["offset"], 3)
            self.assertEqual(manifest["packets"][1]["device_pts_us"], 1_400_000)
            self.assertEqual(manifest["duration_device_us"], 165_433)
            self.assertEqual(json.loads((dest / "manifest.json").read_text()), manifest)
            with self.assertRaises(FileExistsError):
                save_replay(ring.snapshot(), dest)
