"""Record NVIDIA GPU measurements locally; no model loading or GPU allocation."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time

FIELDS = ("index", "uuid", "name", "memory.total", "memory.used", "utilization.gpu")


def parse_devices(output: str) -> list[dict]:
    devices = []
    indices = set()
    for row in csv.reader(output.splitlines(), skipinitialspace=True):
        if not row:
            continue
        if len(row) != len(FIELDS):
            raise ValueError("Unexpected nvidia-smi columns")
        index, uuid, name, total, used, utilization = (x.strip() for x in row)
        index, total, used, utilization = map(int, (index, total, used, utilization))
        if (index < 0 or index in indices or not uuid or not name or total <= 0
                or not 0 <= used <= total or not 0 <= utilization <= 100):
            raise ValueError("Invalid GPU measurements")
        indices.add(index)
        devices.append({"index": index, "uuid": uuid, "name": name,
                        "total_mib": total, "used_mib": used,
                        "free_mib": total - used, "utilization_percent": utilization})
    if not devices:
        raise ValueError("No NVIDIA GPUs reported")
    return devices


def sample(executable: str = "nvidia-smi") -> dict:
    result = subprocess.run([executable, "--query-gpu=" + ",".join(FIELDS),
                             "--format=csv,noheader,nounits"],
                            capture_output=True, text=True, check=True, timeout=5)
    return {"schema_version": 1, "type": "gpu_sample",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "devices": parse_devices(result.stdout)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", default="nvidia-smi")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.count <= 1800 or not 1 <= args.interval <= 60:
        parser.error("Invalid sample count or interval")
    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as output:
            for index in range(args.count):
                row = json.dumps(sample(args.executable))
                output.write(row + "\n")
                output.flush()
                if index + 1 < args.count:
                    time.sleep(args.interval)
        print(f"Recorded {args.count} samples in {args.out}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"GPU probe stopped: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "GPU probe stopped; completed samples preserved.\n")


if __name__ == "__main__":
    main()
