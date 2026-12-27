"""Own an isolated, read-only scrcpy 4.0 session for a selected MuMu serial."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import secrets
import socket
import subprocess
import time
from uuid import uuid4
import warnings

from capture import adb_run, select_serial
from packet_observer import StreamLost, observe_connection, save_replay
from packet_stream import ReplayRing, Session
from recovery import recover

SERVER_VERSION = "4.0"


def server_args(adb: str, serial: str, remote: str, scid: str, *, fps: int,
                bitrate: int, size: int) -> list[str]:
    if not 1 <= fps <= 30 or not 250_000 <= bitrate <= 8_000_000 or not 480 <= size <= 1920:
        raise ValueError("Invalid video configuration")
    return [adb, "-s", serial, "shell", f"CLASSPATH={remote}", "app_process", "/",
            "com.genymobile.scrcpy.Server", SERVER_VERSION, f"scid={scid}",
            "tunnel_forward=true", "audio=false", "control=false", "cleanup=false",
            "send_device_meta=false", "video_codec=h264", f"max_size={size}",
            f"max_fps={fps}", f"video_bit_rate={bitrate}"]


def stop_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def connect_ready(port: int, process: subprocess.Popen, *, timeout: float = 10) -> socket.socket:
    """Probe only until the forward dummy byte is received; retain that socket."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("scrcpy exited during startup; check the server log")
        connection = None
        try:
            connection = socket.create_connection(("127.0.0.1", port),
                                                  timeout=min(1, max(0.1, deadline - time.monotonic())))
            dummy = connection.recv(1)
        except OSError:
            if connection is not None:
                connection.close()
            # Once a socket connects but stalls, it may already be accepted by
            # the server. Fail rather than stealing its single client slot.
            if connection is not None:
                raise
        else:
            if dummy == b"\0":
                return connection
            connection.close()
            if dummy:
                raise ValueError("Unexpected scrcpy forward handshake")
        time.sleep(0.1)
    raise TimeoutError("scrcpy did not become ready")


def remove_owned_forward(adb: str, serial: str, port: int, target: str) -> None:
    entries = adb_run(adb, "forward", "--list").decode("utf-8", errors="replace")
    if [serial, f"tcp:{port}", target] in [line.split() for line in entries.splitlines()]:
        adb_run(adb, "-s", serial, "forward", "--remove", f"tcp:{port}")


@contextmanager
def stream_session(adb: str, serial: str, server: Path, log: Path, *,
                   fps: int = 15, bitrate: int = 2_000_000, size: int = 1280):
    if not server.is_file():
        raise ValueError("Provide the official matching scrcpy 4.0 server file")
    serial = select_serial(adb, serial)
    scid = f"{secrets.randbelow(0x7fffffff) + 1:08x}"
    remote = f"/data/local/tmp/sbai-{scid}.jar"
    target = f"localabstract:scrcpy_{scid}"
    command = server_args(adb, serial, remote, scid, fps=fps, bitrate=bitrate, size=size)
    log.parent.mkdir(parents=True, exist_ok=True)
    port = None
    process = None
    connection = None
    uploaded = False
    def cleanup(label, operation):
        try:
            operation()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            warnings.warn(f"{label} cleanup failed: {exc}", RuntimeWarning)

    try:
        uploaded = True
        adb_run(adb, "-s", serial, "push", str(server.resolve()), remote, timeout=30)
        assigned = adb_run(adb, "-s", serial, "forward", "--no-rebind", "tcp:0", target)
        port = int(assigned.strip())
        if not 1 <= port <= 65535:
            raise ValueError("ADB did not return a valid allocated port")
        with log.open("xb") as output:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT)
            connection = connect_ready(port, process)
            yield connection
    finally:
        if connection is not None:
            cleanup("socket", connection.close)
        if process is not None:
            cleanup("server process", lambda: stop_process(process))
        if port is not None and 1 <= port <= 65535:
            cleanup("ADB forward", lambda: remove_owned_forward(adb, serial, port, target))
        if uploaded:
            cleanup("server file", lambda: adb_run(adb, "-s", serial, "shell", "rm", "-f", remote))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--max-mib", type=int, default=24)
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--bitrate", type=int, default=2_000_000)
    parser.add_argument("--size", type=int, default=1280)
    parser.add_argument("--out", type=Path, default=Path("data/clips"))
    parser.add_argument("--frames", action="store_true", help="Enable CPU frame sampling")
    parser.add_argument("--max-frames", type=int, default=120)
    parser.add_argument("--event-clips", action="store_true", help="Retain pre/post visual-change clips")
    parser.add_argument("--max-event-clips", type=int, default=8)
    parser.add_argument("--shadow-task", help="Enable read-only local inference on selected frames")
    parser.add_argument("--shadow-port", type=int, default=8000)
    parser.add_argument("--shadow-max-requests", type=int, default=30)
    parser.add_argument("--shadow-gpu-index", type=int, help="Enable GPU admission on this NVIDIA device")
    parser.add_argument("--shadow-min-free-mib", type=int, default=1024)
    parser.add_argument("--shadow-max-gpu-utilization", type=int, default=85)
    parser.add_argument("--retries", type=int, default=0, help="Retry interrupted video transport, at most 3 times")
    args = parser.parse_args()
    if not 1 <= args.duration <= 3600:
        parser.error("--duration must be between 1 and 3600 seconds")
    if args.event_clips and not args.frames:
        parser.error("--event-clips requires --frames")
    if args.shadow_task is not None and not args.frames:
        parser.error("--shadow-task requires --frames")
    if args.shadow_gpu_index is not None and args.shadow_task is None:
        parser.error("--shadow-gpu-index requires --shadow-task")
    if not 0 <= args.retries <= 3:
        parser.error("--retries must be between 0 and 3")
    token = uuid4().hex
    try:
        result = recover(lambda attempt, duration: run_attempt(args, f"{token}-{attempt:02d}", duration),
                         args.duration, args.retries)
        print(json.dumps(result, indent=2))
        if not result["completed"]:
            parser.exit(1, "Capture incomplete; inspect attempt summaries above.\n")
    except (OSError, ValueError, EOFError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Stream stopped: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped; session cleanup attempted.\n")


def run_attempt(args, token: str, duration: int) -> dict:
    log = args.out / f"server-{token}.log"
    worker = None
    worker_stats = None
    try:
        ring = ReplayRing(seconds=args.seconds, max_bytes=args.max_mib * 1024 * 1024)
        observer = None
        events = None
        if args.event_clips:
            from event_replay import EventReplay
            events = EventReplay(ring, args.out / ('events-' + token), max_clips=args.max_event_clips)
        if args.frames:
            try:
                from live_frames import LiveObserver
            except ImportError as exc:
                raise ValueError("Install requirements-video.txt to enable frame sampling") from exc
            frame_folder = args.out / ("frames-" + token)
            if args.shadow_task is not None:
                from inference_worker import InferenceWorker
                from gpu_gate import GpuGate
                gate = (GpuGate(args.shadow_gpu_index, args.shadow_min_free_mib,
                                args.shadow_max_gpu_utilization)
                        if args.shadow_gpu_index is not None else None)
                worker = InferenceWorker(frame_folder, args.out / ("shadow-" + token + ".jsonl"),
                                         args.shadow_task, port=args.shadow_port,
                                         max_requests=args.shadow_max_requests, admission=gate)
            def on_frame(metadata):
                if events is not None:
                    events.on_frame(metadata)
                if worker is not None:
                    worker.submit(metadata)
            observer = LiveObserver(frame_folder, max_frames=args.max_frames, on_frame=on_frame)
        def on_packet(item):
            if events is not None:
                events.on_packet(item)
            if observer is not None:
                if worker is not None and (isinstance(item, Session) or
                        (item.pts_us is None and item.payload != observer.decoder.config)):
                    worker.invalidate(observer.generation + 1)
                observer(item)
        failure = None
        with stream_session(args.adb, args.serial, args.server, log, fps=args.fps,
                            bitrate=args.bitrate, size=args.size) as connection:
            try:
                observe_connection(connection, ring, duration, dummy_consumed=True, on_packet=on_packet)
            except StreamLost as exc:
                failure = str(exc)
                if worker is not None:
                    worker.invalidate(observer.generation + 1)
        if worker is not None:
            worker_stats = worker.close()
        destination = args.out / ("packet-clip-" + token)
        manifest = None
        try:
            replay = ring.snapshot()
        except ValueError:
            if failure is None:
                raise
        else:
            manifest = save_replay(replay, destination)
        result = {"completed": failure is None, "transport_error": failure,
                  "retryable": failure is not None and
                      (worker_stats is None or worker_stats["worker_stopped"]),
                  "path": str(destination) if manifest else None,
                  "device_pts_duration_us": manifest["duration_device_us"] if manifest else None,
                  "bytes": manifest["bytes"] if manifest else 0,
                  "server_log": str(log),
                  "frames": observer.stats() if observer else None,
                  "events": events.finish() if events else None, "shadow": worker_stats}
        # Publish every attempt independently, even if no keyframe was received.
        args.out.mkdir(parents=True, exist_ok=True)
        with (args.out / ("attempt-" + token + ".json")).open("x", encoding="utf-8") as output:
            json.dump(result, output, indent=2)
        return result
    finally:
        if worker is not None and worker_stats is None:
            worker.close()


if __name__ == "__main__":
    main()
