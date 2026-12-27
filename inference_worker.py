"""Bounded latest-frame shadow inference, separate from the capture thread."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from collections.abc import Callable
import json
from pathlib import Path
import threading
import time

from shadow import MODEL, benchmark
from gpu_gate import Admission


@dataclass(frozen=True, slots=True)
class Job:
    sidecar: Path
    sha256: str
    generation: int
    queued_at: float
    sequence: int


class InferenceWorker:
    """One active request and one replaceable pending frame. Never sends input."""

    def __init__(self, frames: Path, output: Path, task: str, *,
                 port: int = 8000, model: str = MODEL, timeout: int = 30,
                 interval: float = 5, max_age: float = 10, max_requests: int = 30,
                 admission: Callable[[], Admission] | None = None):
        if not task.strip() or len(task) > 2000:
            raise ValueError("Invalid inference task")
        if not (1 <= port <= 65535 and 1 <= timeout <= 300 and
                0 <= interval <= 300 and 0 < max_age <= 300 and
                1 <= max_requests <= 1000):
            raise ValueError("Invalid inference worker limits")
        self.frames, self.output, self.task = frames, output, task
        self.port, self.model, self.timeout = port, model, timeout
        self.interval, self.max_age, self.max_requests = interval, max_age, max_requests
        self.admission = admission
        self.condition = threading.Condition()
        self.pending: Job | None = None
        self.active: Job | None = None
        self.latest_sequence = 0
        self.generation = None
        self.closed = False
        self.last_start = float("-inf")
        self.counts = dict(submitted=0, replaced=0, duplicates=0, expired=0,
                           started=0, completed=0, failed=0, discarded=0, resource_skipped=0)
        self.fatal_error = None
        self.errors = output.with_suffix(".errors.jsonl")
        output.parent.mkdir(parents=True, exist_ok=True)
        # Reserve both filenames before starting the worker; never overwrite logs.
        with output.open("x", encoding="utf-8"):
            pass
        with self.errors.open("x", encoding="utf-8"):
            pass
        self.thread = threading.Thread(target=self._run, name="sbai-shadow", daemon=True)
        self.thread.start()

    def invalidate(self, generation: int) -> None:
        """A session/config change makes any previous pending observation obsolete."""
        with self.condition:
            if generation == self.generation:
                return
            self.generation = generation
            if self.pending is not None:
                self.counts["discarded"] += 1
                self.pending = None
            self.condition.notify_all()

    def submit(self, metadata: dict) -> None:
        image = metadata["image"]
        if Path(image).name != image or not image.endswith(".png"):
            raise ValueError("Invalid frame filename")
        generation, sha = metadata["generation"], metadata["sha256"]
        sidecar = (self.frames / image).with_suffix(".json")
        with self.condition:
            if self.closed or self.counts["started"] >= self.max_requests:
                self.counts["discarded"] += 1
                return
            if generation != self.generation:
                self.generation = generation
                if self.pending is not None:
                    self.pending = None
                    self.counts["discarded"] += 1
            if any(job is not None and job.sha256 == sha and job.generation == generation
                   for job in (self.pending, self.active)):
                self.counts["duplicates"] += 1
                return
            self.latest_sequence += 1
            if self.pending is not None:
                self.counts["replaced"] += 1
            self.pending = Job(sidecar, sha, generation, time.monotonic(), self.latest_sequence)
            self.counts["submitted"] += 1
            self.condition.notify_all()

    def _take(self) -> Job | None:
        with self.condition:
            while not self.closed:
                if self.counts["started"] >= self.max_requests:
                    if self.pending is not None:
                        self.counts["discarded"] += 1
                        self.pending = None
                    return None
                if self.pending is None:
                    self.condition.wait()
                    continue
                now = time.monotonic()
                if now - self.pending.queued_at > self.max_age:
                    self.pending = None
                    self.counts["expired"] += 1
                    continue
                delay = self.last_start + self.interval - now
                if delay > 0:
                    self.condition.wait(timeout=min(delay, self.max_age - (now - self.pending.queued_at) + 0.001))
                    continue
                job = self.pending
                self.active, self.pending = job, None
                self.last_start = now
                return job
            return None

    def _run(self) -> None:
        try:
            with self.output.open("a", encoding="utf-8") as proposals, self.errors.open("a", encoding="utf-8") as errors:
                while (job := self._take()) is not None:
                    try:
                        admission = None
                        if self.admission is not None:
                            try:
                                admission = self.admission()
                            except Exception:
                                admission = Admission(False, "admission_error")
                            if not admission.allowed:
                                errors.write(json.dumps({"type": "resource_skip",
                                                         "image_sha256": job.sha256,
                                                         **asdict(admission)}) + "\n")
                                errors.flush()
                                with self.condition:
                                    self.counts["resource_skipped"] += 1
                                continue
                        with self.condition:
                            if self.closed or job.generation != self.generation:
                                self.counts["discarded"] += 1
                                continue
                            if time.monotonic() - job.queued_at > self.max_age:
                                self.counts["expired"] += 1
                                continue
                            self.last_start = time.monotonic()
                            self.counts["started"] += 1
                        record = benchmark(job.sidecar, self.task, port=self.port,
                                           model=self.model, timeout=self.timeout)
                        if record["image_sha256"] != job.sha256:
                            raise ValueError("Queued image no longer matches evidence")
                    except Exception as exc:
                        errors.write(json.dumps({"image_sha256": job.sha256,
                                                 "error_type": type(exc).__name__,
                                                 "error": str(exc)[:1000]}) + "\n")
                        errors.flush()
                        with self.condition:
                            self.counts["failed"] += 1
                    else:
                        with self.condition:
                            stale = (job.generation != self.generation or
                                     job.sequence != self.latest_sequence or
                                     time.monotonic() - job.queued_at > self.max_age)
                        record["live_observation"] = {"generation": job.generation,
                                                      "stale_at_completion": stale}
                        if admission is not None:
                            record["gpu_admission"] = asdict(admission)
                        proposals.write(json.dumps(record, allow_nan=False) + "\n")
                        proposals.flush()
                        with self.condition:
                            self.counts["completed"] += 1
                    finally:
                        with self.condition:
                            self.active = None
        except Exception as exc:
            with self.condition:
                self.fatal_error = f"{type(exc).__name__}: {exc}"
                self.closed = True
                if self.pending is not None:
                    self.counts["discarded"] += 1
                    self.pending = None
                self.condition.notify_all()

    def close(self, *, wait_seconds: float = 5) -> dict:
        """Stop accepting work, drop pending work, and give the active request time."""
        with self.condition:
            self.closed = True
            if self.pending is not None:
                self.counts["discarded"] += 1
                self.pending = None
            self.condition.notify_all()
        self.thread.join(timeout=wait_seconds)
        with self.condition:
            return {**self.counts, "worker_stopped": not self.thread.is_alive(),
                    "fatal_error": self.fatal_error, "output": str(self.output),
                    "errors": str(self.errors)}
