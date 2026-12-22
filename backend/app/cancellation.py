"""CancelToken: how a person stops a run that is working.

A run executes in a worker thread, and Python cannot safely kill a thread. So the
stop is cooperative: the token is a flag that the run looks at between its steps,
plus a way to interrupt the one thing worth interrupting, a running SQL query.

    request (HTTP thread)             run (worker thread)
    token.request()   sets the flag   token.check()            raises RunCancelledError
    token.interrupt() stops the SQL   with token.stopping(f):  f() stops what runs in the block

This module knows nothing about runs, SQL or LLMs, so every layer may use it.
"""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


class RunCancelledError(Exception):
    """The run was stopped by a person. Not a failure: agents must let it pass."""


class CancelToken:
    def __init__(self) -> None:
        self._requested = threading.Event()
        self._lock = threading.Lock()  # guards _stop, and keeps a stop call inside its block
        self._stop: Callable[[], None] | None = None

    @property
    def requested(self) -> bool:
        return self._requested.is_set()

    def request(self) -> bool:
        """Ask the run to stop. False when it was asked before."""
        with self._lock:
            first = not self._requested.is_set()
            self._requested.set()
        return first

    def interrupt(self) -> None:
        """Stop the work of the current stopping() block, if there is one."""
        with self._lock:
            if self._stop is None:
                return
            try:
                self._stop()
            except Exception:  # the run still stops at its next check
                logger.warning("Could not interrupt the running query", exc_info=True)

    def check(self) -> None:
        if self.requested:
            raise RunCancelledError("The run was stopped.")

    @contextmanager
    def stopping(self, stop: Callable[[], None]) -> Iterator[None]:
        """While the block runs, interrupt() calls stop().

        Leaving the block waits for a stop() in progress, so it can never hit the
        next query on the same connection, which may belong to another run.
        """
        with self._lock:
            self.check()
            self._stop = stop
        try:
            yield
        finally:
            with self._lock:
                self._stop = None
