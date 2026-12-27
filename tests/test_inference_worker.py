import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from inference_worker import InferenceWorker


def frame(index, generation=1):
    return {"image": f"{index:06d}.png", "sha256": f"{index:064x}",
            "generation": generation}


def result(path):
    return {"image_sha256": f"{int(path.stem):064x}", "executed": False}


class WorkerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "proposals.jsonl"

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_latest_pending_replaces_backlog(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        def slow(path, *args, **kwargs):
            calls.append(path.stem)
            if len(calls) == 1:
                entered.set()
                release.wait(3)
            return result(path)
        with patch("inference_worker.benchmark", side_effect=slow):
            worker = InferenceWorker(self.root, self.output, "Inspect", interval=0)
            try:
                worker.submit(frame(1))
                self.assertTrue(entered.wait(3))
                worker.submit(frame(2))
                worker.submit(frame(3))
                release.set()
                self.wait_for(lambda: worker.counts["completed"] == 2)
            finally:
                release.set()
                stats = worker.close()
        self.assertEqual(calls, ["000001", "000003"])
        self.assertEqual(stats["replaced"], 1)
        rows = [json.loads(line) for line in self.output.read_text().splitlines()]
        self.assertTrue(rows[0]["live_observation"]["stale_at_completion"])
        self.assertFalse(rows[1]["live_observation"]["stale_at_completion"])

    def test_generation_invalidates_pending(self):
        entered, release = threading.Event(), threading.Event()
        def slow(path, *args, **kwargs):
            entered.set()
            release.wait(3)
            return result(path)
        with patch("inference_worker.benchmark", side_effect=slow):
            worker = InferenceWorker(self.root, self.output, "Inspect", interval=0)
            try:
                worker.submit(frame(1))
                self.assertTrue(entered.wait(3))
                worker.submit(frame(2))
                worker.invalidate(2)
                release.set()
                self.wait_for(lambda: worker.counts["completed"] == 1)
            finally:
                release.set()
                stats = worker.close()
        self.assertEqual(stats["started"], 1)
        self.assertEqual(stats["discarded"], 1)
        self.assertTrue(json.loads(self.output.read_text())["live_observation"]["stale_at_completion"])

    def test_request_cap_and_errors(self):
        with patch("inference_worker.benchmark", side_effect=OSError("offline")):
            worker = InferenceWorker(self.root, self.output, "Inspect", interval=0, max_requests=1)
            try:
                worker.submit(frame(1))
                self.wait_for(lambda: worker.counts["failed"] == 1)
                worker.submit(frame(2))
            finally:
                stats = worker.close()
        self.assertEqual(stats["started"], 1)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(self.output.read_text(), "")
        self.assertEqual(json.loads(worker.errors.read_text())["error_type"], "OSError")

    def test_expired_work_not_sent(self):
        with patch("inference_worker.benchmark", side_effect=lambda path, *a, **k: result(path)):
            worker = InferenceWorker(self.root, self.output, "Inspect", interval=1, max_age=.05)
            try:
                worker.submit(frame(1))
                self.wait_for(lambda: worker.counts["completed"] == 1)
                worker.submit(frame(2))
                self.wait_for(lambda: worker.counts["expired"] == 1)
            finally:
                stats = worker.close()
        self.assertEqual(stats["started"], 1)

    def test_shutdown_reports_active_request(self):
        entered, release = threading.Event(), threading.Event()
        def slow(path, *args, **kwargs):
            entered.set()
            release.wait(3)
            return result(path)
        with patch("inference_worker.benchmark", side_effect=slow):
            worker = InferenceWorker(self.root, self.output, "Inspect", interval=0)
            try:
                worker.submit(frame(1))
                self.assertTrue(entered.wait(3))
                worker.submit(frame(1))
                worker.submit(frame(2))
                stats = worker.close(wait_seconds=0)
                self.assertFalse(stats["worker_stopped"])
                self.assertEqual(stats["duplicates"], 1)
                self.assertEqual(stats["discarded"], 1)
            finally:
                release.set()
                self.assertTrue(worker.close()["worker_stopped"])
        self.assertEqual(worker.counts["started"], 1)
