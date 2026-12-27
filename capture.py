"""Read-only, bounded ADB screenshot recorder. No host input or GPU dependency."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import time
from datetime import datetime, timezone
from uuid import uuid4
import zlib


def canonical_serial(value: str) -> str:
    match = re.fullmatch(r"(?:localhost|127\.0\.0\.1):(\d{1,5})", value)
    if not match or not 1 <= int(match[1]) <= 65535:
        raise ValueError("Select a local MuMu ADB TCP serial, e.g. 127.0.0.1:7555")
    return "127.0.0.1:" + str(int(match[1]))


def adb_run(adb: str, *args: str, timeout: float = 6) -> bytes:
    return subprocess.run(
        [adb, *args], check=True, capture_output=True, timeout=timeout
    ).stdout


def select_serial(adb: str, requested: str) -> str:
    target = canonical_serial(requested)
    devices = adb_run(adb, "devices").decode("utf-8", errors="replace")
    for line in devices.splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[1] != "device":
            continue
        try:
            if canonical_serial(fields[0]) == target:
                return fields[0]
        except ValueError:
            continue
    raise ValueError(f"Device {target} is not online; connect it in ADB first.")


def png_size(payload: bytes) -> tuple[int, int]:
    if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("ADB returned a non-PNG screenshot")
    offset = 8
    dimensions = None
    has_data = False
    while offset + 12 <= len(payload):
        length, kind = struct.unpack_from(">I4s", payload, offset)
        end = offset + 12 + length
        if end > len(payload):
            break
        body = payload[offset + 8:end - 4]
        crc = struct.unpack_from(">I", payload, end - 4)[0]
        if zlib.crc32(kind + body) != crc:
            raise ValueError("Corrupt PNG chunk")
        if offset == 8:
            if kind != b"IHDR" or length != 13:
                raise ValueError("Missing PNG header")
            dimensions = struct.unpack_from(">II", body)
            if not all(0 < side <= 16384 for side in dimensions):
                raise ValueError("Invalid PNG dimensions")
        if kind == b"IDAT":
            has_data = True
        if kind == b"IEND":
            if length == 0 and end == len(payload) and dimensions and has_data:
                return dimensions
            break
        offset = end
    raise ValueError("Incomplete PNG screenshot")


def capture(adb: str, serial: str, folder: Path, index: int) -> dict:
    started = time.monotonic()
    captured_at = datetime.now(timezone.utc).isoformat()
    payload = adb_run(adb, "-s", serial, "exec-out", "screencap", "-p")
    elapsed_ms = round((time.monotonic() - started) * 1000, 2)
    width, height = png_size(payload)
    image = folder / f"{index:06d}.png"
    metadata = {
        "schema_version": 1, "type": "observation", "index": index,
        "captured_at_utc": captured_at, "device": serial,
        "image": image.name, "width": width, "height": height,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "capture_ms": elapsed_ms, "bytes": len(payload),
    }
    image.write_bytes(payload)
    sidecar = image.with_suffix(".json")
    temporary = sidecar.with_suffix(".tmp")
    temporary.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    temporary.replace(sidecar)
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--out", type=Path, default=Path("data"))
    parser.add_argument("--count", type=int, default=1, choices=range(1, 61),
                        metavar="1-60")
    parser.add_argument("--interval", type=float, default=5)
    args = parser.parse_args()
    if not 2 <= args.interval <= 300:
        parser.error("--interval must be between 2 and 300 seconds")
    try:
        serial = select_serial(args.adb, args.serial)
        folder = args.out / ("session-" + uuid4().hex)
        folder.mkdir(parents=True, exist_ok=False)
        print(f"Recording to {folder}", flush=True)
        for index in range(args.count):
            print(json.dumps(capture(args.adb, serial, folder, index)), flush=True)
            if index + 1 < args.count:
                time.sleep(args.interval)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Capture stopped: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Capture stopped by user. Completed records preserved.\n")


if __name__ == "__main__":
    main()
