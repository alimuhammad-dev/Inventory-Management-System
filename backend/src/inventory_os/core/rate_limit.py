import time
from collections import defaultdict
from threading import Lock


class RateLimiter:
    """In-process fixed-window rate limiter (no Redis — measured requirement only).

    Windows are keyed by an arbitrary string (e.g. "login:ip:email").
    """

    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()

    def check(self, key: str, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        current = now if now is not None else time.monotonic()
        with self._lock:
            window_start = current - self.window_seconds
            hits = [t for t in self._hits[key] if t > window_start]
            if len(hits) >= self.limit:
                oldest = min(hits)
                retry_after = max(1, int(oldest + self.window_seconds - current) + 1)
                self._hits[key] = hits
                return False, retry_after
            hits.append(current)
            self._hits[key] = hits
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()