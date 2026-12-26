"""RunExecutor: runs workflows in background threads, so HTTP requests return at once.

A run takes 10 s to minutes (LLM calls, SQL) and may wait hours for a human. An
HTTP request must not wait that long, so the API hands the work to this executor
and answers immediately; the browser follows the run through its SSE events.

    POST /runs                 -> executor.start(run_id)            -> runner.start()        in a worker
    POST /runs/{id}/approval   -> executor.submit_decision(...)
                                    runner.accept_decision()  now, in the request (fast checks, 409 on error)
                                    runner.continue_run()     later, in a worker
    POST /runs/{id}/cancel     -> executor.cancel(run_id)           -> runner.cancel()       now, in the request

The pool has MAX_CONCURRENT_RUNS worker threads. More runs wait in its queue with
status "pending" until a worker is free; that also caps LLM spending per moment.
A paused run holds no thread: graph.invoke() returns at the interrupt.
The work belongs to the team of the request that handed it over (app/teams).

Threads, not asyncio: the agents, the LLM client and the database code are
synchronous, and a thread per active run is simple and enough for an MVP.
"""

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from uuid import UUID

from app.agents import ApprovalDecision
from app.teams.scope import in_this_scope

from .runner import RunOutcome, WorkflowRunner

logger = logging.getLogger(__name__)


class RunExecutor:
    def __init__(self, runner: WorkflowRunner, max_workers: int):
        self.runner = runner
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="workflow-run")
        #: Called in a worker after a run has ended, however it ended (the plans of dashboards wait for that).
        self.on_finished: Callable[[UUID], None] | None = None

    def start(self, run_id: UUID) -> Future:
        """Queue a pending run."""
        return self._pool.submit(in_this_scope(self._execute), self.runner.start, run_id)

    def submit_decision(self, run_id: UUID, decision: ApprovalDecision) -> Future:
        """Accept a reviewer's decision now (raises RunNotResumableError) and continue the run in the background."""
        self.runner.accept_decision(run_id, decision)
        return self._pool.submit(in_this_scope(self._execute), self.runner.continue_run, run_id)

    def cancel(self, run_id: UUID) -> None:
        """Stop a run (raises RunNotCancellableError). A queued one ends now; its worker finds it cancelled."""
        self.runner.cancel(run_id)
        self.submit(self._tell, run_id)  # a paused run ends in runner.cancel(); a working one tells it again itself

    def submit(self, work: Callable[..., object], *args: object) -> None:
        """Other work for the background, e.g. going on with the dashboards that were being built."""
        try:
            self._pool.submit(in_this_scope(work), *args)
        except RuntimeError:  # shutting down: the next start picks it up
            logger.info("The server stops: %s is left for the next start", getattr(work, "__name__", work))

    def shutdown(self) -> None:
        """Stop taking work. Queued runs are dropped (the next start marks them failed);
        a run that is executing finishes its current node before the process exits."""
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _execute(self, step: Callable[[UUID], RunOutcome], run_id: UUID) -> RunOutcome | None:
        # Nobody waits for this result: log failures here, or they would vanish with the thread.
        try:
            outcome = step(run_id)
        except Exception:
            logger.exception("Run %s: %s failed", run_id, step.__name__)
            return None
        logger.info("Run %s: %s -> %s", run_id, step.__name__, outcome.status.value)
        self._tell(run_id)
        return outcome

    def _tell(self, run_id: UUID) -> None:
        if self.on_finished is not None:
            self.on_finished(run_id)  # looks at the status itself: a paused run has not ended
