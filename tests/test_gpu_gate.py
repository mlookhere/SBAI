import subprocess
import unittest
from unittest.mock import patch

from gpu_gate import Admission, GpuGate


class GpuGateTests(unittest.TestCase):
    def test_thresholds_and_device_selection(self):
        devices = {"devices": [
            {"index": 0, "free_mib": 100, "utilization_percent": 99},
            {"index": 1, "free_mib": 1024, "utilization_percent": 85}]}
        with patch("gpu_gate.sample", return_value=devices):
            self.assertEqual(GpuGate(1)(), Admission(True, "admitted", 1024, 85))
            self.assertEqual(GpuGate(0)().reason, "low_free_vram")
            self.assertEqual(GpuGate(1, max_utilization=84)().reason, "high_gpu_utilization")
            self.assertEqual(GpuGate(2)().reason, "gpu_not_found")

    def test_unavailable_measurements_fail_closed(self):
        for exc in (FileNotFoundError(), ValueError(), subprocess.TimeoutExpired("nvidia-smi", 5)):
            with self.subTest(exc=exc), patch("gpu_gate.sample", side_effect=exc):
                self.assertEqual(GpuGate(0)(), Admission(False, "gpu_measurement_unavailable"))

    def test_limits(self):
        for args in ((-1,), (0, -1), (0, 1024, 101)):
            with self.assertRaises(ValueError):
                GpuGate(*args)
