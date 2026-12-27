"""CPU video decoding and bounded visual sampling for read-only observation."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
import json
import hashlib
import time
import struct
import zlib

import av
import numpy as np

from packet_stream import Packet, Session

MICROSECOND = Fraction(1, 1_000_000)


@dataclass(frozen=True, slots=True)
class Frame:
    pts_us: int
    received_ns: int
    rgb: np.ndarray


class Decoder:
    """Decode all required reference frames, but convert only sampled frames."""
    def __init__(self, *, sample_ms: int = 500):
        if not 100 <= sample_ms <= 5000:
            raise ValueError("Invalid sampling interval")
        self.interval = sample_ms * 1000
        self.session = None
        self.config = b""
        self.codec = None
        self.last_sample = None
        self.latest: Frame | None = None

    def reset(self) -> None:
        self.codec = None
        self.last_sample = None
        self.latest = None

    def feed(self, item: Session | Packet) -> list[Frame]:
        if isinstance(item, Session):
            self.session = item
            self.config = b""
            self.reset()
            return []
        if self.session is None:
            raise ValueError("Frame before video session")
        if item.pts_us is None:
            if item.payload != self.config:
                self.config = item.payload
                self.reset()
            return []
        payload = item.payload
        if self.codec is None:
            if not self.config or not item.keyframe:
                return []
            self.codec = av.CodecContext.create("h264", "r")
            self.codec.thread_count = 1
            payload = self.config + payload
        packet = av.Packet(payload)
        packet.pts = packet.dts = item.pts_us
        packet.time_base = MICROSECOND
        result = []
        for frame in self.codec.decode(packet):
            if frame.pts is None or frame.time_base is None:
                raise ValueError("Decoded frame has no device timestamp")
            pts = int(frame.pts * frame.time_base / MICROSECOND)
            if (frame.width, frame.height) != (self.session.width, self.session.height):
                raise ValueError("Decoded dimensions differ from session")
            if self.last_sample is not None and pts < self.last_sample:
                raise ValueError("Decoded timestamp regressed")
            if self.last_sample is not None and pts - self.last_sample < self.interval:
                continue
            rgb = frame.to_ndarray(format="rgb24")
            rgb.setflags(write=False)
            sample = Frame(pts, time.monotonic_ns(), rgb)
            self.latest = sample
            self.last_sample = pts
            result.append(sample)
        return result


class ChangeDetector:
    """Compare against the last emitted frame, not the previous sample."""
    def __init__(self, *, threshold: float = 0.04, heartbeat_ms: int = 5000):
        if not 0 < threshold <= 1 or not 500 <= heartbeat_ms <= 60_000:
            raise ValueError("Invalid change detector settings")
        self.threshold = threshold
        self.heartbeat_us = heartbeat_ms * 1000
        self.reference = None
        self.last_event = None

    def reset(self) -> None:
        self.reference = None
        self.last_event = None

    def check(self, frame: Frame) -> tuple[str, float] | None:
        rgb = frame.rgb
        height, width = rgb.shape[:2]
        rows = np.linspace(0, height - 1, 64, dtype=int)
        cols = np.linspace(0, width - 1, 36, dtype=int)
        thumb = rgb[rows[:, None], cols].astype(np.int16)
        score = 0.0 if self.reference is None else float(
            np.abs(thumb - self.reference).mean() / 255)
        if self.reference is None:
            reason = "initial"
        elif score >= self.threshold:
            reason = "visual_change"
        elif frame.pts_us - self.last_event >= self.heartbeat_us:
            reason = "heartbeat"
        else:
            return None
        self.reference = thumb
        self.last_event = frame.pts_us
        return reason, score


def png_bytes(rgb: np.ndarray) -> bytes:
    """Encode sampled RGB as PNG without an additional imaging dependency."""
    height, width, channels = rgb.shape
    if channels != 3 or rgb.dtype != np.uint8:
        raise ValueError("Expected uint8 RGB")
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload +
                struct.pack(">I", zlib.crc32(kind + payload)))
    raw = b"".join(b"\0" + row.tobytes() for row in rgb)
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, level=3)) + chunk(b"IEND", b""))


class LiveObserver:
    """Single-threaded observation consumer; retain only selected keyframes."""
    def __init__(self, folder: Path, *, max_frames: int = 120, sample_ms: int = 500,
                 on_frame: Callable[[dict], None] | None = None):
        if not 1 <= max_frames <= 1000:
            raise ValueError("Invalid evidence frame cap")
        self.folder = folder
        self.on_frame = on_frame
        self.max_frames = max_frames
        self.decoder = Decoder(sample_ms=sample_ms)
        self.detector = ChangeDetector()
        self.saved = 0
        self.sampled = 0
        self.suppressed = 0
        self.generation = 0
        folder.mkdir(parents=True, exist_ok=False)

    def __call__(self, item: Session | Packet) -> None:
        if isinstance(item, Session) or (
            isinstance(item, Packet) and item.pts_us is None
            and item.payload != self.decoder.config
        ):
            self.detector.reset()
            self.generation += 1
        for frame in self.decoder.feed(item):
            self.sampled += 1
            event = self.detector.check(frame)
            if event is None:
                continue
            if self.saved >= self.max_frames:
                self.suppressed += 1
                continue
            reason, score = event
            payload = png_bytes(frame.rgb)
            image = self.folder / f"{self.saved:06d}.png"
            image.write_bytes(payload)
            metadata = {"schema_version": 1, "type": "stream_frame",
                        "generation": self.generation, "device_pts_us": frame.pts_us,
                        "host_decode_monotonic_ns": frame.received_ns,
                        "image": image.name, "sha256": hashlib.sha256(payload).hexdigest(),
                        "bytes": len(payload), "width": frame.rgb.shape[1],
                        "height": frame.rgb.shape[0], "reason": reason, "change": score}
            tmp = image.with_suffix(".tmp")
            tmp.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            tmp.replace(image.with_suffix(".json"))
            self.saved += 1
            if self.on_frame is not None:
                self.on_frame(metadata)

    def stats(self) -> dict:
        return {"sampled": self.sampled, "saved": self.saved,
                "suppressed_by_cap": self.suppressed}
