"""Read-only scrcpy 4.0 H.264 packet reader and bounded replay memory."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import BinaryIO
import struct

SESSION = 1 << 63
CONFIG = 1 << 62
KEYFRAME = 1 << 61
PTS_MASK = KEYFRAME - 1
MAX_PACKET_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Session:
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class Packet:
    payload: bytes
    pts_us: int | None
    keyframe: bool = False


def read_exact(stream: BinaryIO, size: int, *, allow_eof: bool = False) -> bytes | None:
    data = bytearray()
    while len(data) < size:
        part = stream.read(size - len(data))
        if not part:
            if allow_eof and not data:
                return None
            raise EOFError("Truncated scrcpy stream")
        data.extend(part)
    return bytes(data)


def handshake(stream: BinaryIO) -> None:
    """Forward tunnel with dummy byte, no device name, stream metadata enabled."""
    if read_exact(stream, 1) != b"\0":
        raise ValueError("Unexpected scrcpy forward handshake")
    if read_exact(stream, 4) != b"h264":
        raise ValueError("Only H.264 is supported")


def read_packet(stream: BinaryIO) -> Session | Packet | None:
    header = read_exact(stream, 12, allow_eof=True)
    if header is None:
        return None
    flags, size = struct.unpack(">QI", header)
    if flags & SESSION:
        control, width, height = struct.unpack(">III", header)
        if control not in (0x80000000, 0x80000001):
            raise ValueError("Unsupported scrcpy session flags")
        if not 1 <= width <= 8192 or not 1 <= height <= 8192:
            raise ValueError("Invalid video dimensions")
        return Session(width, height)
    if not 1 <= size <= MAX_PACKET_BYTES:
        raise ValueError("Invalid scrcpy packet length")
    payload = read_exact(stream, size)
    assert payload is not None
    if flags & CONFIG:
        return Packet(payload, None)
    return Packet(payload, flags & PTS_MASK, bool(flags & KEYFRAME))


@dataclass(frozen=True, slots=True)
class Replay:
    session: Session
    config: bytes
    packets: tuple[Packet, ...]

    @property
    def duration_us(self) -> int:
        return self.packets[-1].pts_us - self.packets[0].pts_us


class ReplayRing:
    """Keep only one capture session and complete keyframe-led GOPs.

    The byte limit covers retained encoded payload (not Python object overhead).
    The packet cap bounds that overhead separately. Drop a GOP rather than
    publishing a clip which begins with an undecodable inter-frame.
    """

    def __init__(self, *, seconds: int = 60, max_bytes: int = 24 * 1024 * 1024,
                 max_packets: int = 4096):
        if not 1 <= seconds <= 900 or not 1 <= max_bytes <= 256 * 1024 * 1024:
            raise ValueError("Invalid replay limit")
        if not 1 <= max_packets <= 65536:
            raise ValueError("Invalid packet limit")
        self.window_us = seconds * 1_000_000
        self.max_bytes = max_bytes
        self.max_packets = max_packets
        self.session: Session | None = None
        self.config = b""
        self.gops: deque[list[Packet]] = deque()
        self.payload_bytes = 0
        self.packet_count = 0
        self.last_pts: int | None = None

    def _drop(self) -> None:
        group = self.gops.popleft()
        self.payload_bytes -= sum(len(packet.payload) for packet in group)
        self.packet_count -= len(group)

    def _clear(self) -> None:
        self.gops.clear()
        self.payload_bytes = self.packet_count = 0

    def append(self, item: Session | Packet) -> None:
        if isinstance(item, Session):
            self._clear()
            self.session = item
            self.config = b""
            self.last_pts = None
            return
        if self.session is None:
            raise ValueError("Video packet before session header")
        if item.pts_us is None:
            if item.payload != self.config:
                self._clear()
                self.config = item.payload if len(item.payload) <= self.max_bytes else b""
            return
        if self.last_pts is not None and item.pts_us < self.last_pts:
            self._clear()
            raise ValueError("Non-monotonic video timestamps")
        self.last_pts = item.pts_us
        if not self.config:
            return
        if item.keyframe:
            self.gops.append([])
        if not self.gops:
            return
        self.gops[-1].append(item)
        self.payload_bytes += len(item.payload)
        self.packet_count += 1
        while self.gops and (
            self.payload_bytes + len(self.config) > self.max_bytes
            or self.packet_count > self.max_packets
            or item.pts_us - self.gops[0][0].pts_us > self.window_us
        ):
            self._drop()

    def snapshot(self, seconds: int | None = None) -> Replay:
        if self.session is None or not self.gops:
            raise ValueError("No complete keyframe-led replay available")
        if seconds is not None and not 1 <= seconds <= 900:
            raise ValueError("Invalid clip length")
        groups = list(self.gops)
        if seconds is not None:
            end = groups[-1][-1].pts_us
            while len(groups) > 1 and end - groups[1][0].pts_us >= seconds * 1_000_000:
                groups.pop(0)
        return Replay(self.session, self.config, tuple(packet for group in groups for packet in group))
