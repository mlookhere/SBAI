import io
import unittest
from unittest.mock import MagicMock

from packet_observer import StreamLost, observe_connection
from packet_stream import ReplayRing
from recovery import recover


class RecoveryTests(unittest.TestCase):
    def test_recovery_keeps_attempts_separate(self):
        now = [0]
        calls = []
        def run(attempt, duration):
            calls.append((attempt, duration))
            now[0] += 3
            return {"completed": attempt == 1, "retryable": attempt == 0,
                    "path": str(attempt)}
        def sleep(delay):
            now[0] += delay
        result = recover(run, 10, 2, clock=lambda: now[0], sleep=sleep)
        self.assertEqual(calls, [(0, 10), (1, 6)])
        self.assertTrue(result["completed"])
        self.assertEqual(result["interrupted_attempts"], 1)
        self.assertEqual([x["path"] for x in result["attempts"]], ["0", "1"])

    def test_retry_limit(self):
        calls = []
        def run(attempt, duration):
            calls.append(attempt)
            return {"completed": False, "retryable": True}
        result = recover(run, 60, 2, clock=lambda: 0, sleep=lambda _: None)
        self.assertFalse(result["completed"])
        self.assertEqual(calls, [0, 1, 2])

    def test_deadline_or_nonretryable_stops(self):
        for retryable in (False, True):
            result = recover(lambda *_: {"completed": False, "retryable": retryable},
                             1, 3, clock=lambda: 0, sleep=lambda _: self.fail("unexpected retry"))
            self.assertEqual(len(result["attempts"]), 1)
            self.assertFalse(result["completed"])

    def test_storage_error_not_retried(self):
        def fail(*args):
            raise OSError("disk full")
        with self.assertRaisesRegex(OSError, "disk full"):
            recover(fail, 60, 3, sleep=lambda _: self.fail("unexpected retry"))

    def test_wire_eof_retryable_but_invalid_codec_not(self):
        conn = MagicMock()
        conn.makefile.return_value.__enter__.return_value = io.BytesIO(b"h264")
        with self.assertRaises(StreamLost):
            observe_connection(conn, ReplayRing(), 1, dummy_consumed=True)
        conn.makefile.return_value.__enter__.return_value = io.BytesIO(b"h265")
        with self.assertRaises(ValueError):
            observe_connection(conn, ReplayRing(), 1, dummy_consumed=True)
