"""Bounded transport recovery. Never combine evidence across stream attempts."""
from __future__ import annotations

from collections.abc import Callable
import math
import time


def recover(run: Callable[[int, int], dict], duration: int, retries: int,
            *, clock=time.monotonic, sleep=time.sleep) -> dict:
    if not 1 <= duration <= 3600 or not 0 <= retries <= 3:
        raise ValueError("Invalid recovery limits")
    deadline = clock() + duration
    attempts = []
    for attempt in range(retries + 1):
        remaining = math.ceil(deadline - clock())
        if remaining <= 0:
            break
        result = run(attempt, remaining)
        attempts.append(result)
        if result["completed"] or not result["retryable"] or attempt == retries:
            break
        delay = 2 ** attempt
        if deadline - clock() <= delay:
            break
        sleep(delay)
    return {"completed": bool(attempts and attempts[-1]["completed"]),
            "interrupted_attempts": sum(not item["completed"] for item in attempts),
            "attempts": attempts}
