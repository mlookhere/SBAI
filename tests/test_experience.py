import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from capture import capture
from experience import connect, ingest, review, summary, transition
from test_capture import PNG
from shadow import benchmark


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = self.root / "session"
        self.session.mkdir()
        with patch("capture.adb_run", return_value=PNG):
            capture("adb", "127.0.0.1:7555", self.session, 0)
        self.sidecar = self.session / "000000.json"
        self.row = {"schema_version": 1, "type": "shadow_proposal", "executed": False,
                    "verified_correct": None, "model_requested": "local",
                    "prompt_sha256": "a" * 64, "elapsed_ms": 10, "task": "Inspect mail",
                    "image_sha256": hashlib.sha256(PNG).hexdigest(),
                    "proposal": {"action_type": "wait"}, "parse_error": None}
        self.db = connect(self.root / "experience.sqlite3")
        self.addCleanup(self.db.close)

    def test_import_idempotent_and_persistent(self):
        first = ingest(self.db, self.root, self.session, [self.row], "train")
        self.assertEqual(first, ingest(self.db, self.root, self.session, [self.row], "train"))
        with connect(self.root / "experience.sqlite3") as other:
            self.assertEqual(summary(other)["proposals"], 1)
            self.assertEqual(summary(other)["unreviewed"], 1)
        other.close()

    def test_partition_conflict(self):
        ingest(self.db, self.root, self.session, [self.row], "heldout")
        with self.assertRaises(ValueError):
            ingest(self.db, self.root, self.session, [self.row], "train")
        self.assertEqual(summary(self.db)["partitions"], {"heldout": 1})

    def test_atomic_import(self):
        invalid = {**self.row, "image_sha256": "b" * 64}
        with self.assertRaises(ValueError):
            ingest(self.db, self.root, self.session, [self.row, invalid], "train")
        self.assertEqual(summary(self.db)["proposals"], 0)
        self.assertEqual(summary(self.db)["images"], 0)

    def test_review_separate_and_immutable(self):
        ident = ingest(self.db, self.root, self.session, [self.row], "train")[0]
        review(self.db, ident, "correct", "human", "Wait is appropriate here")
        self.assertEqual(summary(self.db)["verdicts"], {"correct": 1})
        original = json.loads(self.db.execute("SELECT record FROM proposals").fetchone()[0])
        self.assertIsNone(original["verified_correct"])
        self.assertFalse(original["executed"])
        with self.assertRaises(sqlite3.IntegrityError):
            review(self.db, ident, "incorrect", "human", "second review")

    def test_malformed_cannot_be_approved(self):
        row = {**self.row, "proposal": None, "parse_error": "Invalid response"}
        ident = ingest(self.db, self.root, self.session, [row], "train")[0]
        with self.assertRaises(ValueError):
            review(self.db, ident, "correct", "human", "test")

    def test_transition_is_not_model_execution(self):
        from test_capture import chunk
        import struct
        import zlib
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0")) + chunk(b"IEND"))
        with patch("capture.adb_run", return_value=png):
            capture("adb", "127.0.0.1:7555", self.session, 1)
        ident = transition(self.db, self.root, self.sidecar, self.session / "000001.json",
                           "train", "human", "Screen changed during manual play")
        row = json.loads(self.db.execute("SELECT record FROM transitions WHERE id=?", (ident,)).fetchone()[0])
        self.assertFalse(row["causality_verified"])
        self.assertFalse(row["action_executed_by_sbai"])
        self.assertEqual(summary(self.db)["proposals"], 0)

    def test_tampered_image_rejected(self):
        (self.session / "000000.png").write_bytes(PNG + b"x")
        with self.assertRaises(ValueError):
            ingest(self.db, self.root, self.session, [self.row], "train")
