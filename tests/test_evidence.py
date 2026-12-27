import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from capture import capture
from evidence import inspect_session, verify_record
from test_capture import PNG


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        with patch("capture.adb_run", return_value=PNG):
            capture("adb", "127.0.0.1:7555", self.folder, 0)
        self.sidecar = self.folder / "000000.json"
        self.image = self.folder / "000000.png"

    def test_valid_session(self):
        self.assertEqual(inspect_session(self.folder),
                         {"valid": 1, "errors": [], "total_bytes": len(PNG)})

    def test_tampered_image(self):
        self.image.write_bytes(PNG[:-1] + b"x")
        self.assertEqual(inspect_session(self.folder)["valid"], 0)
        self.assertIn("hash mismatch", inspect_session(self.folder)["errors"][0]["error"])

    def test_path_traversal(self):
        data = json.loads(self.sidecar.read_text())
        data["image"] = "../000000.png"
        self.sidecar.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            verify_record(self.sidecar)

    def test_orphaned_image(self):
        self.sidecar.unlink()
        self.assertEqual(inspect_session(self.folder)["valid"], 0)
        self.assertTrue(inspect_session(self.folder)["errors"])

    def test_empty_session(self):
        self.sidecar.unlink()
        self.image.unlink()
        self.assertTrue(inspect_session(self.folder)["errors"])

    def test_invalid_record(self):
        self.sidecar.write_text("[]")
        self.assertEqual(inspect_session(self.folder)["valid"], 0)
