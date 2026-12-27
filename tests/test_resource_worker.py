import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from gpu_gate import Admission
from inference_worker import InferenceWorker


def frame(index, generation=1):
    return {"image": f"{index:06d}.png", "sha256": f"{index:064x}",
            "generation": generation}


class ResourceWorkerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_denied_then_admitted_without_consuming_request_budget(self):
        gate_results = iter([Admission(False, "low_free_vram"), Admission(True, "admitted")])
        with patch("inference_worker.benchmark", return_value={"image_sha256": f"{2:064x}"}) as model:
            worker = InferenceWorker(self.root, self.root / "out.jsonl", "Inspect",
                                     interval=0, max_requests=1, admission=lambda: next(gate_results))
            try:
                worker.submit(frame(1))
                self.wait_for(lambda: worker.counts["resource_skipped"] == 1)
                worker.submit(frame(2))
                self.wait_for(lambda: worker.counts["completed"] == 1)
            finally:
                stats = worker.close()
        self.assertEqual(stats["started"], 1)
        self.assertEqual(stats["resource_skipped"], 1)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(json.loads(worker.errors.read_text())["reason"], "low_free_vram")

    def test_slow_probe_does_not_block_submission_or_allow_invalidated_job(self):
        entered, release = threading.Event(), threading.Event()
        def gate():
            entered.set()
            release.wait(3)
            return Admission(True, "admitted")
        with patch("inference_worker.benchmark") as model:
            worker = InferenceWorker(self.root, self.root / "out.jsonl", "Inspect",
                                     interval=0, admission=gate)
            try:
                worker.submit(frame(1))
                self.assertTrue(entered.wait(3))
                worker.submit(frame(2))
                worker.invalidate(2)
                release.set()
                self.wait_for(lambda: worker.counts["discarded"] == 2)
            finally:
                release.set()
                stats = worker.close()
        self.assertEqual(stats["started"], 0)
        model.assert_not_called()

    def test_gate_exception_is_reported_without_inference(self):
        def gate():
            raise RuntimeError("probe error")
        with patch("inference_worker.benchmark") as model:
            worker = InferenceWorker(self.root, self.root / "out.jsonl", "Inspect",
                                     interval=0, admission=gate)
            try:
                worker.submit(frame(1))
                self.wait_for(lambda: worker.counts["resource_skipped"] == 1)
            finally:
                stats = worker.close()
        self.assertEqual(stats["started"], 0)
        model.assert_not_called()
        self.assertEqual(json.loads(worker.errors.read_text())["reason"], "admission_error")
