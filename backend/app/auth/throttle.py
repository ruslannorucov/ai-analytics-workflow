"""Slow down guessing: a few tries per name, then a pause.

Kept in memory, because the platform runs as one process (docs/deployment.md). A restart
forgets it, which gives a guesser a handful of tries more.
"""

import threading
import time
from collections.abc import Callable


class AttemptThrottle:
    def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic):
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def attempt(self, key: str) -> int:
        """Count a try before it is checked, so tries at the same moment count too.

        Returns 0 when it may go on, else the seconds to wait.
        """
        now = self._clock()
        with self._lock:
            self._forget_old(now)
            recent = self._attempts.setdefault(key, [])
            if len(recent) >= self._limit:
                return max(1, round(recent[0] + self._window - now))
            recent.append(now)
            return 0

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)

    def _forget_old(self, now: float) -> None:
        for key, times in list(self._attempts.items()):
            recent = [t for t in times if now - t < self._window]
            if recent:
                self._attempts[key] = recent
            else:
                del self._attempts[key]
