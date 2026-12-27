import json
from pathlib import Path
import tempfile
import unittest

from event_replay import EventReplay
from packet_stream import Packet, ReplayRing, Session


class EventReplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.ring = ReplayRing(seconds=20)
        self.events = EventReplay(self.ring, self.folder, pre_seconds=3,
                                  post_seconds=2, cooldown_seconds=5, max_clips=1)
        self.feed(Session(720, 1280))
        self.feed(Packet(b"cfg", None))

    def feed(self, item):
        self.ring.append(item)
        self.events.on_packet(item)

    def frame(self, seconds, reason="visual_change"):
        self.events.on_frame({"reason": reason, "image": "000001.png",
                              "sha256": "a" * 64, "generation": 2,
                              "device_pts_us": seconds * 1_000_000, "change": 0.1})

    def video(self, start, end):
        for seconds in range(start, end + 1):
            self.feed(Packet(b"x", seconds * 1_000_000, seconds % 2 == 0))

    def test_preserves_pre_and_post(self):
        self.video(0, 5)
        self.frame(5)
        self.video(6, 6)
        self.assertEqual(self.events.saved, 0)
        self.video(7, 7)
        manifest = json.loads((self.folder / "event-000000" / "manifest.json").read_text())
        self.assertEqual(manifest["event"]["actual_pre_us"], 3_000_000)
        self.assertEqual(manifest["event"]["actual_post_us"], 2_000_000)
        self.assertTrue(manifest["event"]["pre_complete"])
        self.assertTrue(manifest["event"]["post_complete"])
        self.assertEqual(manifest["event"]["frame_sha256"], "a" * 64)
        self.assertTrue(manifest["packets"][0]["keyframe"])
        self.frame(10)
        self.assertEqual(self.events.finish(), {"saved": 1, "dropped": 0, "suppressed": 1})

    def test_no_heartbeat_clip_and_rotation_drops_pending(self):
        self.video(0, 4)
        self.frame(4, "heartbeat")
        self.assertIsNone(self.events.pending)
        self.frame(4)
        self.feed(Session(1280, 720))
        self.assertEqual(self.events.finish()["dropped"], 1)
        self.assertEqual(self.events.saved, 0)

    def test_incomplete_pre_is_reported(self):
        self.video(0, 1)
        self.frame(1)
        self.video(2, 3)
        event = json.loads((self.folder / "event-000000" / "manifest.json").read_text())["event"]
        self.assertFalse(event["pre_complete"])
        self.assertTrue(event["post_complete"])

    def test_evicted_event_not_mislabeled(self):
        self.video(0, 2)
        self.frame(2)
        # Simulate a long gap, beyond the ring retention window.
        self.feed(Packet(b"x", 25_000_000, True))
        self.assertEqual(self.events.finish()["dropped"], 1)
        self.assertEqual(self.events.saved, 0)

    def test_pending_and_stop(self):
        self.video(0, 2)
        self.frame(2)
        self.frame(2)
        self.assertEqual(self.events.finish(), {"saved": 0, "dropped": 1, "suppressed": 1})
