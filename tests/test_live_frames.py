import tempfile
from pathlib import Path
import unittest
from fractions import Fraction

import av
import numpy as np

from capture import png_size
from live_frames import ChangeDetector, Decoder, Frame, LiveObserver, png_bytes
from packet_stream import Packet, Session


def sample(value, pts):
    return Frame(pts, 1, np.full((64, 36, 3), value, dtype=np.uint8))


def encoded_packets():
    """Real H264 via bundled libx264, not a mocked decoder."""
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = 64, 64
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 10)
    encoder.framerate = Fraction(10, 1)
    encoder.options = {"preset": "ultrafast", "tune": "zerolatency", "g": "10"}
    packets = []
    for i in range(10):
        frame = av.VideoFrame.from_ndarray(np.full((64, 64, 3), i * 20, dtype=np.uint8),
                                          format="rgb24")
        frame.pts = i
        packets.extend(encoder.encode(frame))
    packets.extend(encoder.encode(None))
    return packets


class LiveFrameTests(unittest.TestCase):
    def test_change_and_heartbeat(self):
        detector = ChangeDetector()
        self.assertEqual(detector.check(sample(0, 0))[0], "initial")
        self.assertIsNone(detector.check(sample(2, 500_000)))
        self.assertEqual(detector.check(sample(20, 1_000_000))[0], "visual_change")
        self.assertIsNone(detector.check(sample(20, 2_000_000)))
        self.assertEqual(detector.check(sample(20, 6_000_000))[0], "heartbeat")
        detector.reset()
        self.assertEqual(detector.check(sample(20, 0))[0], "initial")

    def test_png_valid(self):
        self.assertEqual(png_size(png_bytes(sample(20, 0).rgb)), (36, 64))

    def test_waits_for_config_and_keyframe(self):
        decoder = Decoder()
        decoder.feed(Session(64, 64))
        self.assertEqual(decoder.feed(Packet(b"x", 0, True)), [])
        decoder.feed(Packet(b"cfg", None))
        self.assertEqual(decoder.feed(Packet(b"x", 1)), [])
        self.assertIsNone(decoder.latest)

    def test_real_h264_and_sampling(self):
        decoder = Decoder(sample_ms=500)
        decoder.feed(Session(64, 64))
        packets = encoded_packets()
        first = bytes(packets[0])
        # The first access unit contains SPS/PPS and IDR; extract only SPS/PPS.
        import re
        starts = list(re.finditer(b"\\x00\\x00\\x00?\\x01", first))
        config = b"".join(first[m.start():starts[i + 1].start() if i + 1 < len(starts) else len(first)]
                          for i, m in enumerate(starts) if first[m.end()] & 31 in (7, 8))
        self.assertTrue(config)
        decoder.feed(Packet(config, None))
        output = []
        for packet in packets:
            output.extend(decoder.feed(Packet(bytes(packet), int(packet.pts * packet.time_base * 1_000_000),
                                               packet.is_keyframe)))
        self.assertEqual([x.pts_us for x in output], [0, 500_000])
        self.assertEqual(output[-1].rgb.shape, (64, 64, 3))
        self.assertGreater(output[-1].rgb.mean(), output[0].rgb.mean())
        self.assertFalse(output[-1].rgb.flags.writeable)
        decoder.feed(Session(64, 64))
        self.assertIsNone(decoder.latest)

    def test_frame_cap(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            observer = LiveObserver(Path(temp) / "frames", max_frames=1)
            with patch.object(observer.decoder, "feed", return_value=[sample(0, 0), sample(100, 1_000_000)]):
                observer(Packet(b"x", 0))
            self.assertEqual(observer.stats(), {"sampled": 2, "saved": 1, "suppressed_by_cap": 1})
            self.assertEqual(len(list(observer.folder.glob("*.png"))), 1)
            self.assertTrue((observer.folder / "000000.json").is_file())
