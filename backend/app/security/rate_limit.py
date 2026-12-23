"""In-memory sliding-window rate limiter keyed by client IP and bucket.

Limitation: state lives in this process only. The demo API runs as a single
uvicorn worker (see ``compose.yaml``), so a per-process limiter is exact for
the deployment; running multiple workers would multiply every limit. No new
infrastructure (Redis, etc.) is added for the single-user demo.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque


class SlidingWindowLimiter:
    """One-minute sliding window counter with per-bucket limits.

    ``check`` either records one hit and returns ``None`` (allowed) or returns
    the ``Retry-After`` seconds (>= 1) when the bucket is full (denied, no hit
    recorded). Thread-safe for concurrent sync callers; the API is async and
    single-threaded per event loop in practice.
    """

    def __init__(self, window_seconds: float = 60.0, *, max_keys: int = 4096) -> None:
        self.window_seconds = float(window_seconds)
        self.max_keys = int(max_keys)
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def check(
        self,
        bucket: str,
        key: str,
        limit: int,
        *,
        now: float | None = None,
    ) -> int | None:
        """Record one hit in ``(bucket, key)`` unless ``limit`` is already reached.

        Returns ``None`` when allowed, or an integer ``Retry-After`` in seconds
        (at least 1) when the request should be rejected with 429.
        """
        current = time.monotonic() if now is None else float(now)
        cutoff = current - self.window_seconds
        entry_key = (bucket, key)
        with self._lock:
            hits = self._hits.get(entry_key)
            if hits is None:
                hits = deque()
                self._hits[entry_key] = hits
            else:
                while hits and hits[0] <= cutoff:
                    hits.popleft()
            if limit > 0 and len(hits) >= limit:
                retry_after = max(1, math.ceil(hits[0] + self.window_seconds - current))
                return int(retry_after)
            hits.append(current)
            if len(self._hits) > self.max_keys:
                self._prune(cutoff)
            return None

    def reset(self) -> None:
        """Drop all recorded hits (tests)."""
        with self._lock:
            self._hits.clear()

    def _prune(self, cutoff: float) -> None:
        stale = [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]
        for key in stale:
            del self._hits[key]
