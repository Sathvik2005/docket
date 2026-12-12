"""A small in-process fixed-window rate limiter.

Per process: with several API replicas the effective limit is multiplied by the replica
count. It bounds abuse of a single endpoint without any extra service; put a gateway
limiter in front for a hard global limit.
"""

from __future__ import annotations

import threading
import time

MAX_KEYS = 10_000


class RateLimiter:
    def __init__(self, limit: int, window_s: float = 60.0) -> None:
        self.limit, self.window_s = limit, window_s
        self._hits: dict[str, tuple[float, int]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, now: float | None = None) -> float:
        """Count one request. Returns 0 if allowed, else the seconds until the window resets."""
        if self.limit <= 0:
            return 0.0
        now = time.monotonic() if now is None else now
        with self._lock:
            start, count = self._hits.get(key, (now, 0))
            if now - start >= self.window_s:
                start, count = now, 0
            if count >= self.limit:
                return max(self.window_s - (now - start), 0.001)
            if key not in self._hits and len(self._hits) >= MAX_KEYS:
                self._hits = {k: v for k, v in self._hits.items() if now - v[0] < self.window_s}
            self._hits[key] = (start, count + 1)
            return 0.0
