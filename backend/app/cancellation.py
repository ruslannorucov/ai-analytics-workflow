"""CancelToken: how a person stops a run that is working.

A run executes in a worker thread, and Python cannot safely kill a thread. So the
stop is cooperative: the token is a flag that the run looks at between its steps,
and the slow things (an LLM call, a query) run in a way the run can walk away from.

    request (HTTP thread)             run (worker thread)
    token.request()   sets the flag   token.check()            raises RunCancelledError
    token.interrupt() wakes the run   token.wait_for(work)     the result of work(), or RunCancelledError at once
                      and stops SQL   with token.stopping(f):  f() is called when the run is stopped in the block

This module knows nothing about runs, SQL or LLMs, so every layer may use it.
"""

import contextvars
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class RunCancelledError(Exception):
    """The run was stopped by a person. Not a failure: agents must let it pass."""


class _Stop:
    """One stopping() block: what to call, and a lock so the call never outlives the block."""

    def __init__(self, call: Callable[[], None]):
        self._call = call
        self._lock = threading.Lock()
        self._open = True

    def run(self) -> None:
        with self._lock:
            if self._open:
                self._call()

    def close(self) -> None:
        with self._lock:
            self._open = False


class CancelToken:
    def __init__(self) -> None:
        self._requested = threading.Event()
        self._lock = threading.Lock()  # guards _stops
        self._stops: list[_Stop] = []  # the open stopping() blocks, outermost first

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
        """Call stop() of every open stopping() block: first the run's own waiting, then e.g. its query."""
        with self._lock:
            stops = list(self._stops)
        for stop in stops:
            try:
                stop.run()
            except Exception:  # the run stops anyway; only the interrupted work goes on until it ends
                logger.warning("Could not interrupt the running work", exc_info=True)

    def check(self) -> None:
        if self.requested:
            raise RunCancelledError("The run was stopped.")

    @contextmanager
    def stopping(self, call: Callable[[], None]) -> Iterator[None]:
        """While the block runs, interrupt() calls call().

        Leaving the block waits for a call() in progress, so it can never hit the
        next query on the same connection, which may belong to another run.
        """
        stop = _Stop(call)
        with self._lock:
            self.check()
            self._stops.append(stop)
        try:
            yield
        finally:
            stop.close()
            with self._lock:
                self._stops.remove(stop)

    def wait_for(self, work: Callable[[], T]) -> T:
        """The result (or error) of work(), or RunCancelledError as soon as the run is stopped.

        work() runs in a thread of its own. When the run is stopped, nobody waits for it
        any more: it ends by itself, and its result is dropped.
        """
        finished = threading.Event()
        outcome: dict[str, Any] = {}

        def run() -> None:
            try:
                outcome["value"] = work()
            except BaseException as exc:  # handed to the waiting thread below
                outcome["error"] = exc
            finally:
                finished.set()

        with self.stopping(finished.set):
            # The copied context keeps the run id in the log lines of the work.
            threading.Thread(target=contextvars.copy_context().run, args=(run,), name="run-work", daemon=True).start()
            finished.wait()
        self.check()
        if "error" in outcome:
            raise outcome["error"]
        return outcome["value"]
