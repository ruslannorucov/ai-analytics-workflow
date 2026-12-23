"""Slow down guessing: some tries, then a pause.

Kept in memory, because the platform runs as one process (docs/deployment.md). A restart
forgets it, which gives a guesser some tries more.
"""

import threading
import time
from collections.abc import Callable, Mapping


class AttemptThrottle:
    def __init__(self, window_seconds: float, clock: Callable[[], float] = time.monotonic):
        self._window = window_seconds
        self._clock = clock
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def attempt(self, limits: Mapping[str, int]) -> int:
        """Count a try under every key, before it is checked, so tries at the same moment count too.

        limits: the most tries per key. Returns 0 when it may go on, else the seconds to wait;
        a try that has to wait is not counted.
        """
        now = self._clock()
        with self._lock:
            self._forget_old(now)
            waits = [self._attempts[key][-limit] + self._window - now
                     for key, limit in limits.items() if len(self._attempts.get(key, ())) >= limit]
            if waits:
                return max(1, round(max(waits)))
            for key in limits:
                self._attempts.setdefault(key, []).append(now)
            return 0

    def take_back(self, limits: Mapping[str, int]) -> None:
        """The try was right: it does not count. The earlier wrong ones still do."""
        with self._lock:
            for key in limits:
                if self._attempts.get(key):
                    self._attempts[key].pop()

    def _forget_old(self, now: float) -> None:
        for key, times in list(self._attempts.items()):
            recent = [t for t in times if now - t < self._window]
            if recent:
                self._attempts[key] = recent
            else:
                del self._attempts[key]
