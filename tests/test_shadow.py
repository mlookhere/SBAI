import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

from capture import capture
from shadow import benchmark, parse_action, request_model
from test_capture import PNG


class ShadowTests(unittest.TestCase):
    def test_parse_click(self):
        self.assertEqual(parse_action('prefix <tool_call>{"action_type":"click","coordinate":[0,1000]}</tool_call>'),
                         {"action_type": "click", "coordinate": [0, 1000]})

    def test_invalid_actions(self):
        for content in ('{"action_type":"click","coordinate":[true,500]}',
                        '{"action_type":"click","coordinate":[1001,500]}',
                        '{"action_type":"input_text","text":"test"}',
                        '{"action_type":"wait","extra":1}',
                        '{"action_type":"wait","action_type":"wait"}'):
            with self.assertRaises(ValueError):
                parse_action("<tool_call>" + content + "</tool_call>")
        with self.assertRaises(ValueError):
            parse_action('<tool_call>{"action_type":"wait"}</tool_call><tool_call>{"action_type":"wait"}</tool_call>')

    def test_loopback_and_no_redirect(self):
        with patch("shadow.http.client.HTTPConnection") as factory:
            conn = factory.return_value
            conn.getresponse.return_value.status = 302
            with self.assertRaises(ValueError):
                request_model(8000, {}, 10)
            factory.assert_called_once_with("127.0.0.1", 8000, timeout=10)
            conn.close.assert_called_once()

    def test_benchmark_never_executes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with patch("capture.adb_run", return_value=PNG):
                capture("adb", "127.0.0.1:7555", folder, 0)
            reply = {"model":"test", "choices":[{"message":{"content":
                      '<tool_call>{"action_type":"wait"}</tool_call>'}, "finish_reason":"stop"}]}
            with patch("shadow.request_model", return_value=reply) as model:
                record = benchmark(folder / "000000.json", "foundation mail")
            self.assertFalse(record["executed"])
            self.assertIsNone(record["verified_correct"])
            self.assertEqual(record["proposal"], {"action_type":"wait"})
            self.assertIn("mail-unlock", record["reference_ids"])
            self.assertIn("data:image/png;base64,", str(model.call_args.args[1]))

    def test_reject_tampered_frame_before_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with patch("capture.adb_run", return_value=PNG):
                capture("adb", "127.0.0.1:7555", folder, 0)
            (folder / "000000.png").write_bytes(PNG + b"x")
            with patch("shadow.request_model") as model:
                with self.assertRaises(ValueError):
                    benchmark(folder / "000000.json", "test")
                model.assert_not_called()

    def test_stream_frame_supported(self):
        import json
        import hashlib
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "000000.png").write_bytes(PNG)
            sidecar = folder / "000000.json"
            sidecar.write_text(json.dumps({"schema_version":1, "type":"stream_frame",
                "image":"000000.png", "sha256":hashlib.sha256(PNG).hexdigest(),
                "bytes":len(PNG), "width":1, "height":1, "generation":1, "device_pts_us":0}))
            reply = {"choices":[{"message":{"content":"bad"}, "finish_reason":"length"}]}
            with patch("shadow.request_model", return_value=reply):
                record = benchmark(sidecar, "test")
            self.assertIsNone(record["proposal"])
            self.assertIsNotNone(record["parse_error"])
