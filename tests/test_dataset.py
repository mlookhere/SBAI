import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from capture import capture
from dataset import export_dataset
from experience import connect, ingest, review
from test_capture import PNG


class DatasetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = self.root / "session"
        self.session.mkdir()
        with patch("capture.adb_run", return_value=PNG):
            capture("adb", "127.0.0.1:7555", self.session, 0)
        self.sha = hashlib.sha256(PNG).hexdigest()
        self.db = connect(self.root / "experience.sqlite3")
        self.addCleanup(self.db.close)
        self.dest = self.root / "export"

    def add(self, task="Inspect mail", action=None, verdict="correct", partition="train", latency=10):
        row = {"schema_version": 1, "type": "shadow_proposal", "executed": False,
               "verified_correct": None, "model_requested": "local",
               "prompt_sha256": "a" * 64, "elapsed_ms": latency, "task": task,
               "image_sha256": self.sha, "proposal": action or {"action_type": "wait"},
               "parse_error": None}
        ident = ingest(self.db, self.root, self.session, [row], partition)[0]
        if verdict:
            review(self.db, ident, verdict, "human", "Reviewed original frame")
        return ident

    def test_export_portable_verified_and_deduplicated(self):
        self.add()
        self.add(latency=20)
        self.add(task="Different objective")
        self.add(task="Unreviewed", verdict=None)
        self.add(task="Wrong", verdict="incorrect")
        self.add(task="Unknown", verdict="uncertain")
        manifest = export_dataset(self.db, self.root, self.dest)
        self.assertEqual(manifest["examples"], 2)
        self.assertEqual(manifest["unique_images"], 1)
        self.assertEqual(manifest["excluded"], {"unreviewed":1, "incorrect":1,
            "uncertain":1, "duplicates":1, "conflicting_cases":0})
        data = (self.dest / "examples.jsonl").read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), manifest["examples_sha256"])
        for line in data.splitlines():
            row = json.loads(line)
            self.assertFalse(row["executed"])
            self.assertFalse(row["outcome_verified"])
            self.assertEqual((self.dest / row["image"]).read_bytes(), PNG)
        self.assertEqual(json.loads((self.dest / "manifest.json").read_text()), manifest)

    def test_heldout_only_not_exported(self):
        self.add(partition="heldout")
        with self.assertRaises(ValueError):
            export_dataset(self.db, self.root, self.dest)
        self.assertFalse(self.dest.exists())

    def test_conflicting_targets_excluded(self):
        self.add()
        self.add(action={"action_type": "navigate_back"})
        self.add(task="Safe other task")
        result = export_dataset(self.db, self.root, self.dest)
        self.assertEqual(result["examples"], 1)
        self.assertEqual(result["excluded"]["conflicting_cases"], 1)

    def test_negative_review_of_same_target_excluded(self):
        self.add()
        self.add(latency=20, verdict="incorrect")
        with self.assertRaises(ValueError):
            export_dataset(self.db, self.root, self.dest)

    def test_tamper_after_review_fails_atomically(self):
        self.add()
        (self.session / "000000.png").write_bytes(PNG + b"tamper")
        with self.assertRaises(ValueError):
            export_dataset(self.db, self.root, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(self.root.glob(".partial-*")), [])

    def test_existing_destination_is_not_overwritten(self):
        self.add()
        self.dest.mkdir()
        marker = self.dest / "marker"
        marker.write_text("original")
        with self.assertRaises(FileExistsError):
            export_dataset(self.db, self.root, self.dest)
        self.assertEqual(marker.read_text(), "original")
