"""Validate completed capture records before using them in a dataset."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from capture import canonical_serial, png_size


def verify_record(sidecar: Path) -> dict:
    if sidecar.is_symlink():
        raise ValueError("Symbolic links are not allowed in evidence")
    record = json.loads(sidecar.read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError("Expected a metadata object")
    if record.get("schema_version") != 1 or record.get("type") not in ("observation", "stream_frame"):
        raise ValueError("Unsupported observation schema")
    if record["type"] == "observation":
        index = record["index"]
        if type(index) is not int or index < 0:
            raise ValueError("Invalid observation index")
        expected = f"{index:06d}"
        canonical_serial(record["device"])
    else:
        expected = sidecar.stem
        if not expected.isascii() or not expected.isdecimal() or len(expected) < 6:
            raise ValueError("Invalid frame index")
        for key in ("generation", "device_pts_us"):
            if type(record[key]) is not int or record[key] < 0:
                raise ValueError("Invalid frame metadata")
    if sidecar.stem != expected or record["image"] != expected + ".png":
        raise ValueError("Image name does not match observation index")
    image = sidecar.with_suffix(".png")
    if image.is_symlink():
        raise ValueError("Symbolic links are not allowed in evidence")
    payload = image.read_bytes()
    if len(payload) != record["bytes"]:
        raise ValueError("Screenshot size mismatch")
    if hashlib.sha256(payload).hexdigest() != record["sha256"]:
        raise ValueError("Screenshot hash mismatch")
    if png_size(payload) != (record["width"], record["height"]):
        raise ValueError("Screenshot dimensions mismatch")
    return record


def inspect_session(folder: Path) -> dict:
    if not folder.is_dir():
        raise ValueError("Session directory does not exist")
    valid = []
    errors = []
    for sidecar in sorted(folder.glob("*.json")):
        try:
            valid.append(verify_record(sidecar))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append({"file": sidecar.name, "error": str(exc)})
    for image in sorted(folder.glob("*.png")):
        if not image.with_suffix(".json").is_file():
            errors.append({"file": image.name, "error": "Missing completed metadata"})
    if not valid and not errors:
        errors.append({"file": folder.name, "error": "No completed observations"})
    return {"valid": len(valid), "errors": errors,
            "total_bytes": sum(record["bytes"] for record in valid)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    try:
        result = inspect_session(args.session)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Validation failed: {exc}\n")
    print(json.dumps(result, indent=2))
    if result["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
