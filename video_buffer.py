"""Bounded local H.264 replay buffer. No input injection or AI inference."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
from uuid import uuid4

SEGMENT = re.compile(r"segment-\d{6,}\.ts")


def recording_command(ffmpeg: str, port: int, folder: Path, *, fps: int = 15,
                      segment_seconds: int = 5, segments: int = 12,
                      duration: int = 300) -> list[str]:
    if not (1 <= port <= 65535 and 1 <= fps <= 30 and
            1 <= segment_seconds <= 15 and 2 <= segments <= 60 and
            10 <= duration <= 3600):
        raise ValueError("Invalid recording configuration")
    return [ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin",
            "-rw_timeout", "10000000", "-fflags", "+genpts",
            "-f", "h264", "-r", str(fps), "-i", f"tcp://127.0.0.1:{port}",
            "-map", "0:v:0", "-an", "-c:v", "copy",
            "-bsf:v", f"setts=pts=N/({fps}*TB):dts=N/({fps}*TB):duration=1/({fps}*TB)",
            "-t", str(duration),
            "-f", "hls", "-hls_time", str(segment_seconds),
            "-hls_list_size", str(segments), "-hls_delete_threshold", "1",
            "-hls_flags", "delete_segments+temp_file",
            "-hls_segment_filename", str(folder / "segment-%06d.ts"),
            str(folder / "replay.m3u8")]


def completed_segments(playlist: Path) -> list[tuple[str, float]]:
    """Use only finalized local media entries; reject foreign paths and URLs."""
    lines = playlist.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "#EXTM3U":
        raise ValueError("Invalid HLS playlist")
    result = []
    pending = None
    for line in lines[1:]:
        if line.startswith("#EXTINF:"):
            pending = float(line.removeprefix("#EXTINF:").split(",")[0])
            if not 0 < pending <= 3600:
                raise ValueError("Invalid segment duration")
        elif line and not line.startswith("#"):
            if pending is None or not SEGMENT.fullmatch(line):
                raise ValueError("Unexpected segment name or duration")
            if any(name == line for name, _ in result):
                raise ValueError("Duplicate segment")
            result.append((line, pending))
            pending = None
    if pending is not None or not result:
        raise ValueError("No complete replay snapshot")
    return result


def preserve(playlist: Path, destination: Path, *, seconds: float = 20) -> dict:
    if not 0 < seconds <= 900:
        raise ValueError("Preservation window must be 1–900 seconds")
    entries = completed_segments(playlist)
    selected = []
    total = 0.0
    for entry in reversed(entries):
        selected.append(entry)
        total += entry[1]
        if total >= seconds:
            break
    selected.reverse()
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / (".partial-" + uuid4().hex)
    staging.mkdir()
    try:
        records = []
        for name, length in selected:
            source = playlist.parent / name
            if source.is_symlink():
                raise ValueError("Replay segment must not be a symbolic link")
            payload = source.read_bytes()
            if not payload:
                raise ValueError("Empty replay segment")
            (staging / name).write_bytes(payload)
            records.append({"file": name, "duration_nominal_s": length,
                            "bytes": len(payload),
                            "sha256": hashlib.sha256(payload).hexdigest()})
        manifest = {"schema_version": 1, "type": "video_evidence",
                    "requested_seconds": seconds, "duration_nominal_s": total,
                    "window_complete": total >= seconds,
                    "timing": "raw_h264_nominal_not_action_clock",
                    "segments": records}
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-PLAYLIST-TYPE:VOD",
                 "#EXT-X-TARGETDURATION:" + str(max(1, math.ceil(max(length for _, length in selected))))]
        for name, length in selected:
            lines.extend([f"#EXTINF:{length},", name])
        lines.append("#EXT-X-ENDLIST")
        (staging / "replay.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")
        if destination.exists():
            raise FileExistsError(destination)
        staging.rename(destination)
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    record = subs.add_parser("record")
    record.add_argument("--ffmpeg", default="ffmpeg")
    record.add_argument("--port", type=int, required=True)
    record.add_argument("--out", type=Path, default=Path("data/video"))
    record.add_argument("--fps", type=int, default=15)
    record.add_argument("--segment-seconds", type=int, default=5)
    record.add_argument("--segments", type=int, default=12)
    record.add_argument("--duration", type=int, default=300)
    save = subs.add_parser("preserve")
    save.add_argument("playlist", type=Path)
    save.add_argument("--out", type=Path, default=Path("data/clips"))
    save.add_argument("--seconds", type=float, default=20)
    args = parser.parse_args()
    try:
        if args.command == "record":
            folder = (args.out / ("session-" + uuid4().hex)).resolve()
            command = recording_command(args.ffmpeg, args.port, folder, fps=args.fps,
                                        segment_seconds=args.segment_seconds,
                                        segments=args.segments, duration=args.duration)
            folder.mkdir(parents=True, exist_ok=False)
            print(f"Replay playlist: {folder / 'replay.m3u8'}", flush=True)
            subprocess.run(command, check=True, timeout=args.duration + 20)
        else:
            destination = args.out / ("clip-" + uuid4().hex)
            manifest = preserve(args.playlist, destination, seconds=args.seconds)
            print(json.dumps({"path": str(destination), **manifest}, indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Video operation stopped: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped. Finalized segments remain available.\n")


if __name__ == "__main__":
    main()
