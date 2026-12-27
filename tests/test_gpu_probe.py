import subprocess
import unittest
from unittest.mock import patch

from gpu_probe import parse_devices, sample


class GPUProbeTests(unittest.TestCase):
    def test_multiple_gpus(self):
        devices = parse_devices("0, GPU-abc, RTX 4090, 24564, 18000, 63\n"
                                "1, GPU-def, RTX 3050, 4096, 512, 0")
        self.assertEqual(devices[0]["free_mib"], 6564)
        self.assertEqual(devices[1]["utilization_percent"], 0)

    def test_invalid_and_missing_samples(self):
        for value in ("", "0, GPU-a, RTX, 0, 0, 0",
                      "0, GPU-a, RTX, 10, 11, 0", "0, GPU-a, RTX, 10, N/A, 0",
                      "0, GPU-a, RTX, 10, 1, 101",
                      "0, GPU-a, RTX, 10, 1, 0\n0, GPU-b, RTX, 10, 1, 0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_devices(value)

    def test_sample_uses_bounded_read_only_command(self):
        with patch("gpu_probe.subprocess.run") as run:
            run.return_value.stdout = "0, GPU-a, RTX, 24564, 1000, 1"
            record = sample()
        self.assertEqual(record["devices"][0]["used_mib"], 1000)
        self.assertEqual(run.call_args.kwargs["timeout"], 5)
        self.assertTrue(run.call_args.kwargs["check"])

    def test_unavailable_gpu_is_not_success(self):
        with patch("gpu_probe.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):
                sample()
        with patch("gpu_probe.subprocess.run", side_effect=subprocess.TimeoutExpired("nvidia-smi", 5)):
            with self.assertRaises(subprocess.TimeoutExpired):
                sample()
