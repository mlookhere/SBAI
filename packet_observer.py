"""Read a bounded scrcpy 4.0 session and save timestamped replay evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from collections.abc import Callable
import shutil
import socket
import time
from uuid import uuid4

from packet_stream import Packet, Replay, ReplayRing, Session, handshake, read_exact, read_packet


def save_replay(replay: Replay, destination: Path, *, event: dict | None = None) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / (".partial-" + uuid4().hex)
    staging.mkdir()
    try:
        records = []
        digest = hashlib.sha256()
        offset = len(replay.config)
        with (staging / "video.h264").open("wb") as output:
            output.write(replay.config)
            digest.update(replay.config)
            for packet in replay.packets:
                output.write(packet.payload)
                digest.update(packet.payload)
                records.append({"offset": offset, "bytes": len(packet.payload),
                                "device_pts_us": packet.pts_us, "keyframe": packet.keyframe})
                offset += len(packet.payload)
        manifest = {"schema_version": 1, "type": "timestamped_video_evidence",
                    "codec": "h264", "width": replay.session.width,
                    "height": replay.session.height, "config_bytes": len(replay.config),
                    "bytes": offset, "sha256": digest.hexdigest(),
                    "duration_device_us": replay.duration_us,
                    "clock": "device_presentation_not_host_action_clock", "packets": records}
        if event is not None:
            manifest["event"] = event
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        if destination.exists():
            raise FileExistsError(destination)
        staging.rename(destination)
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging)


class StreamLost(EOFError):
    """Transport ended before the requested observation period."""


def observe_connection(connection: socket.socket, ring: ReplayRing, duration: int,
                       *, dummy_consumed: bool = False,
                       on_packet: Callable[[Session | Packet], None] | None = None) -> None:
    if not 1 <= duration <= 3600:
        raise ValueError("Invalid recording duration")
    deadline = time.monotonic() + duration
    connection.settimeout(5)
    with connection.makefile("rb") as stream:
        try:
            if dummy_consumed:
                if read_exact(stream, 4) != b"h264":
                    raise ValueError("Only H.264 is supported")
            else:
                handshake(stream)
        except (EOFError, OSError) as exc:
            raise StreamLost("Stream handshake interrupted") from exc
        while time.monotonic() < deadline:
            connection.settimeout(max(0.1, min(5, deadline - time.monotonic())))
            try:
                packet = read_packet(stream)
            except TimeoutError as exc:
                if time.monotonic() >= deadline:
                    break
                raise StreamLost("Video stream stalled") from exc
            except (EOFError, OSError) as exc:
                raise StreamLost("Video transport interrupted") from exc
            if packet is None:
                raise StreamLost("Stream disconnected before requested duration")
            ring.append(packet)
            if on_packet is not None:
                on_packet(packet)


def observe(port: int, ring: ReplayRing, duration: int) -> None:
    if not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        observe_connection(connection, ring, duration)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--max-mib", type=int, default=24)
    parser.add_argument("--out", type=Path, default=Path("data/clips"))
    args = parser.parse_args()
    try:
        ring = ReplayRing(seconds=args.seconds, max_bytes=args.max_mib * 1024 * 1024)
        observe(args.port, ring, args.duration)
        destination = args.out / ("packet-clip-" + uuid4().hex)
        result = save_replay(ring.snapshot(), destination)
        print(json.dumps({"path": str(destination), "duration_device_us":
                          result["duration_device_us"], "bytes": result["bytes"]}, indent=2))
    except (OSError, ValueError, EOFError) as exc:
        parser.exit(1, f"Observation stopped: {exc}\n")


if __name__ == "__main__":
    main()
