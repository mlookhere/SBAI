"""Independently check a retained H.264 clip, optionally decoding every packet."""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re

from evidence import verify_record
from packet_stream import MAX_PACKET_BYTES

MAX_CLIP_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_PACKETS = 65536


def integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Invalid video metadata integer")
    return value


def verify_clip(folder: Path, *, frames: Path | None = None, decode: bool = False) -> dict:
    manifest_path, video = folder / "manifest.json", folder / "video.h264"
    if folder.is_symlink() or manifest_path.is_symlink() or video.is_symlink():
        raise ValueError("Symbolic links are not allowed")
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("Oversized manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (manifest["schema_version"], manifest["type"], manifest["codec"]) != (
            1, "timestamped_video_evidence", "h264"):
        raise ValueError("Unsupported video evidence")
    width = integer(manifest["width"], 1, 8192)
    height = integer(manifest["height"], 1, 8192)
    size = integer(manifest["bytes"], 1, MAX_CLIP_BYTES)
    config_size = integer(manifest["config_bytes"], 1, min(size, MAX_PACKET_BYTES))
    packets = manifest["packets"]
    if not isinstance(packets, list) or not 1 <= len(packets) <= MAX_PACKETS:
        raise ValueError("Invalid packet count")
    if video.stat().st_size != size:
        raise ValueError("Video size mismatch")
    codec = None
    decoded = 0
    if decode:
        import av
        codec = av.CodecContext.create("h264", "r")
        codec.thread_count = 1
    def check_frames(items):
        nonlocal decoded
        for frame in items:
            if (frame.width, frame.height) != (width, height):
                raise ValueError("Decoded video dimensions mismatch")
            decoded += 1
    digest = hashlib.sha256()
    offset, previous = config_size, -1
    with video.open("rb") as source:
        config = source.read(config_size)
        if len(config) != config_size:
            raise ValueError("Truncated codec configuration")
        digest.update(config)
        for index, packet in enumerate(packets):
            length = integer(packet["bytes"], 1, MAX_PACKET_BYTES)
            pts = integer(packet["device_pts_us"], 0, (1 << 61) - 1)
            if (type(packet["keyframe"]) is not bool or
                    (index == 0 and not packet["keyframe"]) or
                    integer(packet["offset"], 0, size) != offset or
                    offset + length > size or pts < previous):
                raise ValueError("Invalid packet layout or timestamp")
            payload = source.read(length)
            if len(payload) != length:
                raise ValueError("Truncated video packet")
            digest.update(payload)
            if codec is not None:
                coded = av.Packet((config if index == 0 else b"") + payload)
                coded.pts = coded.dts = pts
                coded.time_base = Fraction(1, 1_000_000)
                check_frames(codec.decode(coded))
            offset += length
            previous = pts
        if source.read(1) or offset != size or digest.hexdigest() != manifest["sha256"]:
            raise ValueError("Video integrity mismatch")
    if codec is not None:
        check_frames(codec.decode(None))
        if not decoded:
            raise ValueError("No decodable video frames")
    first, last = packets[0]["device_pts_us"], previous
    if integer(manifest["duration_device_us"], 0, (1 << 61) - 1) != last - first:
        raise ValueError("Video duration mismatch")
    event = manifest.get("event")
    if event is not None:
        if frames is None:
            raise ValueError("Event clip requires its original frames directory")
        image = event["frame_image"]
        if not isinstance(image, str) or not re.fullmatch(r"[0-9]{6,}\.png", image):
            raise ValueError("Invalid event image name")
        frame = verify_record(frames / Path(image).with_suffix(".json"))
        pts = integer(event["device_pts_us"], first, last)
        if (event["trigger"] != "visual_change" or frame["type"] != "stream_frame"
                or frame["sha256"] != event["frame_sha256"]
                or frame["device_pts_us"] != pts or frame["generation"] != event["generation"]
                or (frame["width"], frame["height"]) != (width, height)
                or frame.get("reason") != "visual_change"
                or not any(p["device_pts_us"] == pts for p in packets)):
            raise ValueError("Event evidence link mismatch")
        for prefix, actual in (("pre", pts - first), ("post", last - pts)):
            requested = integer(event["requested_" + prefix + "_us"], 1, 900_000_000)
            if (event["actual_" + prefix + "_us"] != actual or
                    event[prefix + "_complete"] is not (actual >= requested)):
                raise ValueError("Event window mismatch")
    return {"verified": True, "packets": len(packets), "bytes": size,
            "duration_device_us": last - first, "decoded_frames": decoded if decode else None,
            "event_link_verified": event is not None}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("--frames", type=Path)
    parser.add_argument("--decode", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(verify_clip(args.clip, frames=args.frames, decode=args.decode), indent=2))
    except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        parser.exit(1, f"Video verification failed: {exc}\n")


if __name__ == "__main__":
    main()
