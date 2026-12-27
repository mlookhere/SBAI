"""Optional device-wide GPU admission check for local shadow requests."""
from __future__ import annotations

from dataclasses import dataclass
import subprocess

from gpu_probe import sample


@dataclass(frozen=True, slots=True)
class Admission:
    allowed: bool
    reason: str
    free_mib: int | None = None
    utilization_percent: int | None = None


@dataclass(frozen=True, slots=True)
class GpuGate:
    index: int
    min_free_mib: int = 1024
    max_utilization: int = 85

    def __post_init__(self) -> None:
        if not (0 <= self.index <= 255 and 0 <= self.min_free_mib <= 262144
                and 1 <= self.max_utilization <= 100):
            raise ValueError("Invalid GPU admission limits")

    def __call__(self) -> Admission:
        try:
            devices = sample()["devices"]
        except (OSError, ValueError, subprocess.SubprocessError):
            return Admission(False, "gpu_measurement_unavailable")
        device = next((d for d in devices if d["index"] == self.index), None)
        if device is None:
            return Admission(False, "gpu_not_found")
        free = device["free_mib"]
        utilization = device["utilization_percent"]
        if free < self.min_free_mib:
            reason = "low_free_vram"
        elif utilization > self.max_utilization:
            reason = "high_gpu_utilization"
        else:
            reason = "admitted"
        return Admission(reason == "admitted", reason, free, utilization)
