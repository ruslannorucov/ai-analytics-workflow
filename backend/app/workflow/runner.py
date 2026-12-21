"""WorkflowRunner: starts runs, pauses them for approval (plan, SQL) and resumes them.

    runner = WorkflowRunner(settings, catalog, repository)
    outcome = runner.submit("Why did Khatai sales drop in October?", dataset="restaurant")
    if outcome.status is RunStatus.AWAITING_APPROVAL:
        print(outcome.approval_request["queries"])
        outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))

The LangGraph thread id is the run id, so the checkpoints of a run belong to its
row in app.runs.

The API (Phase 5) drives runs from background threads (see executor.py) and
splits resume() in two: accept_decision() checks and claims the paused run while
the HTTP request waits, continue_run() does the slow work in the background. A lock
guards the paused-run registry, so two approvals of the same run cannot both win.

Checkpointer (checkpoints.py): the API saves checkpoints in PostgreSQL, so a run
that waits for approval survives a restart. Its live tools (LLM client, recorder,
token budget) were in the old process's memory; when a decision arrives for such
a run, _restore() rebuilds them from the run history and the run continues from
its checkpoint. Runs that were executing a node when the process stopped cannot
continue and are marked failed at the next start (recover_interrupted_runs()).
The terminal script and most tests use the in-memory checkpointer.
"""

import functools
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from app.agents import ApprovalDecision, WorkflowState
from app.agents.orchestrator import UNANSWERABLE
from app.chat.results import post_calculation_result
from app.config import Settings
from app.datasets import DatasetCatalog, DatasetError
from app.history import Run, RunRepository, RunStep
from app.llm import LlmCall, LlmError, StructuredLlm, TokenBudget, TokenUsage, create_llm_client
from app.models.agent_outputs import AgentStatus, InsightOutput
from app.logging_config import run_context
from app.models.enums import RunStatus
from app.public_errors import internal_error

from .checkpoints import create_memory_checkpointer
from .definition import WORKFLOW
from .graph import WorkflowContext, build_workflow_graph
from .recorder import RunRecorder

logger = logging.getLogger(__name__)

#: Creates the LLM of one run: (model name, budget, observer) -> StructuredLlm.
LlmFactory = Callable[[str, TokenBudget, Callable[[LlmCall], None]], StructuredLlm]


INTERRUPTED_ERROR = "The server stopped while this run was active, so it cannot continue. Start a new run."


def _logs_tagged_with_run_id(method):
    """Every log line written while the method works on a run carries that run's id (JSON logs)."""

    @functools.wraps(method)
    def wrapper(self, run_id: UUID, *args, **kwargs):
        with run_context(run_id):
            return method(self, run_id, *args, **kwargs)

    return wrapper


class RunNotResumableError(Exception):
    """The run is not waiting for a decision (unknown, finished, lost, or already decided)."""


@dataclass(frozen=True)
class RunOutcome:
    run_id: UUID
    status: RunStatus
    approval_request: dict[str, Any] | None = None  # set when status is awaiting_approval
    result: InsightOutput | None = None
    error: str | None = None


class WorkflowRunner:
    def __init__(
        self,
        settings: Settings,
        datasets: DatasetCatalog,
        repository: RunRepository,
        *,
        checkpointer: BaseCheckpointSaver | None = None,
        llm_factory: LlmFactory | None = None,
    ):
        self.settings = settings
        self.datasets = datasets
        self.repository = repository
        self.checkpointer = checkpointer or create_memory_checkpointer()
        self.graph = build_workflow_graph(self.checkpointer, WORKFLOW)
        self._llm_factory = llm_factory or self._default_llm
        self._lock = threading.Lock()  # guards the two registries below (runs execute in several threads)
        self._paused: dict[UUID, WorkflowContext] = {}  # waiting for a human decision
        self._decided: dict[UUID, tuple[WorkflowContext, ApprovalDecision]] = {}  # decision accepted, not continued yet

    # -- public --------------------------------------------------------------------------

    def submit(self, question: str, model: str | None = None, dataset: str | None = None) -> RunOutcome:
        """Record a new run and start it (the terminal script uses this). Raises UnknownDatasetError."""
        dataset = self.datasets.get(dataset or self.datasets.default_id).id
        run = self.repository.create_run(question=question, model=model or self.settings.llm_model, dataset=dataset)
        return self.start(run.id)

    @_logs_tagged_with_run_id
    def start(self, run_id: UUID) -> RunOutcome:
        """Run a pending run until it ends or pauses for approval."""
        run = self.repository.get_run(run_id)
        if run is None or run.status is not RunStatus.PENDING:
            raise RunNotResumableError(f"Run {run_id} is not pending.")
        price = self.settings.model_price(run.model)
        if price is None:
            logger.warning("No price for model %s (LLM_PRICES): run %s gets no cost estimate", run.model, run_id)
        recorder = RunRecorder(self.repository, run_id, WORKFLOW, price=price, model=run.model,
                               price_of=self.settings.model_price)
        recorder.run_started(run.question, run.model)  # raises if another thread started it first
        try:
            ctx = self._context(run, recorder)
        except Exception as exc:  # e.g. no API key: the run fails visibly instead of staying "running"
            if isinstance(exc, (LlmError, DatasetError)):  # written for users, e.g. "GEMINI_API_KEY is not set."
                logger.error("Run %s could not start: %s", run_id, exc)
                error = f"The run could not start: {exc}"[:500]
            else:
                error = internal_error(logger, "The run could not start because of an internal error", exc,
                                       log_message=f"Run {run_id} could not start")
            recorder.run_finished(RunStatus.FAILED, error=error)
            return RunOutcome(run_id, RunStatus.FAILED, error=error)
        file = bool(ctx.dataset and ctx.dataset.kind == "file")
        return self._drive(ctx, {"question": run.question, "dataset": run.dataset, "file": file})

    def resume(self, run_id: UUID, decision: ApprovalDecision) -> RunOutcome:
        """Continue a paused run with the reviewer's decision (both halves in this thread)."""
        self.accept_decision(run_id, decision)
        return self.continue_run(run_id)

    @_logs_tagged_with_run_id
    def accept_decision(self, run_id: UUID, decision: ApprovalDecision) -> None:
        """Check that the run waits for approval here, claim it and record the decision. Fast.

        A run paused by an earlier process (before a restart) is restored from its
        checkpoint here. Raises RunNotResumableError when the run does not wait for
        approval, or when another decision for it was accepted first.
        """
        with self._lock:
            if run_id in self._decided:
                raise RunNotResumableError(f"Run {run_id} already has a decision.")
            ctx = self._paused.get(run_id) or self._restore(run_id)
            snapshot = self.graph.get_state(_config(run_id), subgraphs=True) if ctx else None
            requests = _approval_requests(snapshot) if snapshot else []
            if ctx is None or not requests:
                raise RunNotResumableError(f"Run {run_id} is not waiting for approval.")
            self._paused.pop(run_id, None)
            self._decided[run_id] = (ctx, decision)
        try:
            ctx.recorder.approval_received(requests[0]["node_id"], decision.approved, decision.feedback)
        except Exception:
            with self._lock:  # not recorded: the run keeps waiting for a decision
                del self._decided[run_id]
                self._paused[run_id] = ctx
            raise

    @_logs_tagged_with_run_id
    def continue_run(self, run_id: UUID) -> RunOutcome:
        """Run an accepted decision until the run ends or pauses again. Slow (LLM, SQL)."""
        with self._lock:
            claimed = self._decided.pop(run_id, None)
        if claimed is None:
            raise RunNotResumableError(f"Run {run_id} has no accepted decision to continue with.")
        ctx, decision = claimed
        return self._drive(ctx, Command(resume=decision.model_dump()))

    def recover_interrupted_runs(self) -> list[UUID]:
        """Mark runs that a stopped process left unfinished as failed. Call once at startup.

        A run that waits for approval and has its checkpoint (PostgreSQL
        checkpointer) is kept: it continues when the reviewer decides. Every other
        unfinished run was executing (or queued) in the stopped process and cannot
        continue. Each one gets node_failed / run_completed events, so a browser
        following or replaying it sees it end.
        """
        waiting = [
            run.id for run in self.repository.list_runs_with_status(RunStatus.AWAITING_APPROVAL)
            if self._waits_for_approval(run.id)
        ]
        recovered = self.repository.fail_unfinished_runs(INTERRUPTED_ERROR, keep=waiting)
        for run, steps in recovered:
            recorder = RunRecorder(self.repository, run.id, WORKFLOW)
            recorder.run_interrupted(run, steps)
            self._forget(run.id)
        if recovered:
            logger.warning("Marked %d interrupted run(s) as failed", len(recovered))
        if waiting:
            logger.info("%d run(s) still wait for approval and can continue", len(waiting))
        return [run.id for run, _ in recovered]

    # -- internals -----------------------------------------------------------------------

    def _drive(self, ctx: WorkflowContext, graph_input: Any) -> RunOutcome:
        run_id = ctx.run_id
        try:
            state: dict = self.graph.invoke(graph_input, _config(run_id), context=ctx)
        except Exception as exc:  # a failure outside the agents (they turn their own errors into results)
            error = internal_error(logger, "The run stopped because of an internal error", exc,
                                   log_message=f"Run {run_id} crashed")
            return self._finish(ctx, RunStatus.FAILED, error=error)

        interrupts = state.get("__interrupt__")
        if interrupts:
            request = interrupts[0].value
            with self._lock:  # registered before the event, so an approval can follow it at once
                self._paused[run_id] = ctx
            ctx.recorder.awaiting_approval(request["node_id"], request, ctx.llm.usage_for(request["node_id"]))
            return RunOutcome(run_id, RunStatus.AWAITING_APPROVAL, approval_request=request)

        status, error = _final_status(state)
        insight: InsightOutput | None = state.get("insight")
        return self._finish(ctx, status, insight=insight, error=error, unanswerable=_unanswerable(state))

    def _finish(
        self, ctx: WorkflowContext, status: RunStatus, *, insight: InsightOutput | None = None, error: str | None = None,
        unanswerable: bool = False,
    ) -> RunOutcome:
        with self._lock:
            self._paused.pop(ctx.run_id, None)
        final = insight.model_dump(mode="json") if insight and insight.payload else None
        # A calculation asked for in the chat answers there too, before run_completed tells the
        # browser to read the chat again.
        run = self.repository.get_run(ctx.run_id)
        if run is not None:
            post_calculation_result(self.repository, run, status, insight, error, unanswerable=unanswerable)
        ctx.recorder.run_finished(status, final_result=final, error=error)
        self._forget(ctx.run_id)
        return RunOutcome(ctx.run_id, status, result=insight, error=error)

    def _context(self, run: Run, recorder: RunRecorder, steps: list[RunStep] | None = None) -> WorkflowContext:
        """The live tools of a run. `steps`: its recorded steps, when it continues after a restart."""
        budget = TokenBudget(
            max_tokens_per_run=self.settings.llm_max_tokens_per_run,
            daily_token_limit=self.settings.llm_daily_token_limit,
            used_today=self.repository.tokens_used_today(exclude_run=run.id),
        )
        for step in steps or []:  # tokens this run used before the restart still count
            budget.record(step.node_id, TokenUsage(step.prompt_tokens, step.completion_tokens))
        template = self.datasets.get(run.dataset)  # UnknownDatasetError when its template was removed
        return WorkflowContext(
            run_id=run.id,
            llm=self._llm_factory(run.model, budget, recorder.llm_call),
            data_source=self.datasets.data_source(template.id),
            dataset=template,
            activity=recorder,
            recorder=recorder,
            plan_approval=self.settings.plan_approval and run.trigger == "initial",
            plan_max_attempts=self.settings.plan_max_attempts,
            sql_approval_mode=self.settings.sql_approval_mode,
            sql_max_attempts=self.settings.sql_max_attempts,
        )

    def _restore(self, run_id: UUID) -> WorkflowContext | None:
        """Rebuild the context of a run that an earlier process paused for approval."""
        run = self.repository.get_run(run_id)
        if run is None or run.status is not RunStatus.AWAITING_APPROVAL or not self._waits_for_approval(run_id):
            return None
        steps = self.repository.list_steps(run_id)
        recorder = RunRecorder.resumed(self.repository, run_id, WORKFLOW, steps,
                                       price=self.settings.model_price(run.model), model=run.model,
                                       price_of=self.settings.model_price)
        try:
            ctx = self._context(run, recorder, steps)
        except (LlmError, DatasetError) as exc:  # e.g. the API key was removed; the run keeps waiting
            raise RunNotResumableError(f"Run {run_id} cannot continue now: {exc}") from None
        logger.info("Run %s restored from its checkpoint to continue after approval", run_id)
        return ctx

    def _waits_for_approval(self, run_id: UUID) -> bool:
        try:
            return bool(_approval_requests(self.graph.get_state(_config(run_id), subgraphs=True)))
        except Exception:  # checkpoints unreadable now: keep the run, a decision can try again
            logger.warning("Could not read the checkpoint of run %s", run_id, exc_info=True)
            return True

    def _forget(self, run_id: UUID) -> None:
        """Delete a finished run's checkpoints: its history is in app.runs, the state is not needed again."""
        try:
            self.checkpointer.delete_thread(str(run_id))
        except Exception:
            logger.warning("Could not delete the checkpoints of run %s", run_id, exc_info=True)

    def _default_llm(self, model: str, budget: TokenBudget, observer: Callable[[LlmCall], None]) -> StructuredLlm:
        """The run's model, then its fallbacks (LLM_FALLBACK_MODELS) for when a model is busy."""
        return create_llm_client(self.settings, model, budget, observer)


def _config(run_id: UUID) -> dict:
    return {"configurable": {"thread_id": str(run_id)}}


def _approval_requests(snapshot) -> list[dict]:
    return [interrupt.value for interrupt in snapshot.interrupts]


def _unanswerable(state: WorkflowState) -> bool:
    """The Orchestrator said the data cannot answer the question (its reason is the run's error)."""
    plan = state.get("orchestrator")
    return plan is not None and plan.status is AgentStatus.FAILED and plan.summary == UNANSWERABLE


def _final_status(state: WorkflowState) -> tuple[RunStatus, str | None]:
    insight = state.get("insight")
    if insight is not None:
        if insight.status is AgentStatus.COMPLETED:
            return RunStatus.COMPLETED, None
        if insight.status is AgentStatus.NEEDS_REVIEW:
            return RunStatus.NEEDS_REVIEW, insight.error
        return RunStatus.FAILED, insight.error
    errors = [state[node].error for node in ("orchestrator", "sql_analysis", "data_quality") if node in state and state[node].error]
    error = errors[-1] if errors else "The run ended without an answer."
    rejected = state.get("sql_rejected") or state.get("plan_rejected")
    return (RunStatus.REJECTED if rejected else RunStatus.FAILED), error
