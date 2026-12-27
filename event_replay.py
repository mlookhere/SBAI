"""Retain bounded pre/post-event evidence from the live encoded replay ring."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from packet_observer import save_replay
from packet_stream import Packet, ReplayRing, Session


@dataclass(frozen=True, slots=True)
class Trigger:
    image: str
    generation: int
    pts_us: int
    sha256: str
    score: float


class EventReplay:
    """One pending trigger at a time, with explicit limits and discontinuities."""
    def __init__(self, ring: ReplayRing, folder: Path, *, pre_seconds: int = 10,
                 post_seconds: int = 2, cooldown_seconds: int = 10, max_clips: int = 8):
        if not 1 <= pre_seconds <= 60 or not 1 <= post_seconds <= 10:
            raise ValueError("Invalid event replay window")
        if not 1 <= cooldown_seconds <= 300 or not 1 <= max_clips <= 100:
            raise ValueError("Invalid event replay limits")
        if (pre_seconds + post_seconds) * 1_000_000 > ring.window_us:
            raise ValueError("Event window exceeds rolling history")
        self.ring, self.folder = ring, folder
        self.pre_us = pre_seconds * 1_000_000
        self.post_us = post_seconds * 1_000_000
        self.cooldown_us = cooldown_seconds * 1_000_000
        self.max_clips = max_clips
        self.pending: Trigger | None = None
        self.last_trigger: int | None = None
        self.config = b""
        self.saved = self.dropped = self.suppressed = 0

    def reset(self) -> None:
        if self.pending is not None:
            self.dropped += 1
        self.pending = None
        self.last_trigger = None

    def on_frame(self, metadata: dict) -> None:
        if metadata["reason"] != "visual_change":
            return
        pts = metadata["device_pts_us"]
        if (self.saved >= self.max_clips or self.pending is not None or
                (self.last_trigger is not None and pts - self.last_trigger < self.cooldown_us)):
            self.suppressed += 1
            return
        self.pending = Trigger(metadata["image"], metadata["generation"], pts,
                               metadata["sha256"], metadata["change"])
        self.last_trigger = pts

    def on_packet(self, item: Session | Packet) -> None:
        # The caller has already appended this item to the replay ring.
        if isinstance(item, Session):
            self.config = b""
            self.reset()
            return
        if item.pts_us is None:
            if item.payload != self.config:
                self.config = item.payload
                self.reset()
            return
        trigger = self.pending
        if trigger is None or item.pts_us < trigger.pts_us + self.post_us:
            return
        self.pending = None
        # Select a GOP-aligned clip by device timestamps. If the event was
        # evicted, fail closed instead of labeling unrelated footage.
        try:
            full = self.ring.snapshot()
        except ValueError:
            self.dropped += 1
            return
        from packet_stream import Replay
        start = trigger.pts_us - self.pre_us
        end = trigger.pts_us + self.post_us
        packets = full.packets
        if not packets[0].pts_us <= trigger.pts_us <= packets[-1].pts_us:
            self.dropped += 1
            return
        first = max((i for i, p in enumerate(packets)
                     if p.keyframe and p.pts_us <= start), default=0)
        # A sampled frame can lag the packet stream; do not retain unrelated
        # future footage beyond the first packet covering the requested end.
        last = next((i for i in range(first, len(packets))
                     if packets[i].pts_us >= end), len(packets) - 1)
        selected = packets[first:last + 1]
        replay = Replay(full.session, full.config, selected)
        event = {"trigger": "visual_change", "frame_image": trigger.image,
                 "frame_sha256": trigger.sha256, "generation": trigger.generation,
                 "device_pts_us": trigger.pts_us, "change_score": trigger.score,
                 "requested_pre_us": self.pre_us, "requested_post_us": self.post_us,
                 "actual_pre_us": trigger.pts_us - selected[0].pts_us,
                 "actual_post_us": selected[-1].pts_us - trigger.pts_us,
                 "pre_complete": selected[0].pts_us <= start,
                 "post_complete": selected[-1].pts_us >= end}
        save_replay(replay, self.folder / f"event-{self.saved:06d}", event=event)
        self.saved += 1

    def finish(self) -> dict:
        self.reset()
        return {"saved": self.saved, "dropped": self.dropped, "suppressed": self.suppressed}
