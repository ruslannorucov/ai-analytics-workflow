"""WorkflowRunner: starts runs, pauses them for SQL approval and resumes them.

    runner = WorkflowRunner(settings, data_source, repository)
    outcome = runner.submit("Why did delivery delays increase?")
    if outcome.status is RunStatus.AWAITING_APPROVAL:
        print(outcome.approval_request["queries"])
        outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))

The LangGraph thread id is the run id, so the checkpoints of a run belong to its
row in app.runs.

The API (Phase 5) drives runs from background threads (see executor.py) and
splits resume() in two: accept_decision() checks and claims the paused run while
the HTTP request waits, continue_run() does the slow work in the background. A lock
guards the paused-run registry, so two approvals of the same run cannot both win.

Checkpointer: InMemorySaver keeps paused runs in this process's memory. That is
enough while the terminal script or one API process drives the runs; a paused run
is lost when the process stops (recover_interrupted_runs() marks such runs failed
at the next start). A database checkpointer (langgraph-checkpoint-postgres) can
replace it without changing the agents.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command

from app.agents import ApprovalDecision, WorkflowState
from app.agents.state import CHECKPOINT_TYPES
from app.config import Settings
from app.datasource import DataSource
from app.history import RunRepository
from app.llm import LlmCall, LlmClient, LlmError, StructuredLlm, TokenBudget, create_chat_model
from app.models.agent_outputs import AgentStatus, InsightOutput
from app.models.enums import RunStatus
from app.public_errors import internal_error

from .definition import WORKFLOW
from .graph import WorkflowContext, build_workflow_graph
from .recorder import RunRecorder

logger = logging.getLogger(__name__)

#: Creates the LLM of one run: (model name, budget, observer) -> StructuredLlm.
LlmFactory = Callable[[str, TokenBudget, Callable[[LlmCall], None]], StructuredLlm]


INTERRUPTED_ERROR = "The server stopped while this run was active, so it cannot continue. Start a new run."


class RunNotResumableError(Exception):
    """The run is not paused in this process (unknown, finished or lost on restart)."""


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
        data_source: DataSource,
        repository: RunRepository,
        *,
        checkpointer: BaseCheckpointSaver | None = None,
        llm_factory: LlmFactory | None = None,
    ):
        self.settings = settings
        self.data_source = data_source
        self.repository = repository
        self.graph = build_workflow_graph(checkpointer or create_checkpointer(), WORKFLOW)
        self._llm_factory = llm_factory or self._default_llm
        self._lock = threading.Lock()  # guards the two registries below (runs execute in several threads)
        self._paused: dict[UUID, WorkflowContext] = {}  # waiting for a human decision
        self._decided: dict[UUID, tuple[WorkflowContext, ApprovalDecision]] = {}  # decision accepted, not continued yet

    # -- public --------------------------------------------------------------------------

    def submit(self, question: str, model: str | None = None) -> RunOutcome:
        """Record a new run and start it (the terminal script uses this)."""
        run = self.repository.create_run(question=question, model=model or self.settings.llm_model)
        return self.start(run.id)

    def start(self, run_id: UUID) -> RunOutcome:
        """Run a pending run until it ends or pauses for approval."""
        run = self.repository.get_run(run_id)
        if run is None or run.status is not RunStatus.PENDING:
            raise RunNotResumableError(f"Run {run_id} is not pending.")
        price = self.settings.model_price(run.model)
        if price is None:
            logger.warning("No price for model %s (LLM_PRICES): run %s gets no cost estimate", run.model, run_id)
        recorder = RunRecorder(self.repository, run_id, WORKFLOW, price=price)
        recorder.run_started(run.question, run.model)  # raises if another thread started it first
        try:
            budget = TokenBudget(
                max_tokens_per_run=self.settings.llm_max_tokens_per_run,
                daily_token_limit=self.settings.llm_daily_token_limit,
                used_today=self.repository.tokens_used_today(),
            )
            llm = self._llm_factory(run.model, budget, recorder.llm_call)
        except Exception as exc:  # e.g. no API key: the run fails visibly instead of staying "running"
            if isinstance(exc, LlmError):  # written for users, e.g. "GEMINI_API_KEY is not set."
                logger.error("Run %s could not start: %s", run_id, exc)
                error = f"The run could not start: {exc}"[:500]
            else:
                error = internal_error(logger, "The run could not start because of an internal error", exc,
                                       log_message=f"Run {run_id} could not start")
            recorder.run_finished(RunStatus.FAILED, error=error)
            return RunOutcome(run_id, RunStatus.FAILED, error=error)
        ctx = WorkflowContext(
            run_id=run_id,
            llm=llm,
            data_source=self.data_source,
            activity=recorder,
            recorder=recorder,
            sql_approval_mode=self.settings.sql_approval_mode,
            sql_max_attempts=self.settings.sql_max_attempts,
        )
        return self._drive(ctx, {"question": run.question})

    def resume(self, run_id: UUID, decision: ApprovalDecision) -> RunOutcome:
        """Continue a paused run with the reviewer's decision (both halves in this thread)."""
        self.accept_decision(run_id, decision)
        return self.continue_run(run_id)

    def accept_decision(self, run_id: UUID, decision: ApprovalDecision) -> None:
        """Check that the run waits for approval here, claim it and record the decision. Fast.

        Raises RunNotResumableError when the run is not paused in this process, or when
        another decision for it was accepted first.
        """
        with self._lock:
            ctx = self._paused.get(run_id)
            snapshot = self.graph.get_state(_config(run_id), subgraphs=True) if ctx else None
            requests = _approval_requests(snapshot) if snapshot else []
            if ctx is None or not requests:
                raise RunNotResumableError(f"Run {run_id} is not waiting for approval in this process.")
            del self._paused[run_id]
            self._decided[run_id] = (ctx, decision)
        try:
            ctx.recorder.approval_received(requests[0]["node_id"], decision.approved, decision.feedback)
        except Exception:
            with self._lock:  # not recorded: the run keeps waiting for a decision
                del self._decided[run_id]
                self._paused[run_id] = ctx
            raise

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

        Their paused graph state lived in that process's memory, so nothing can
        continue them. Each one gets node_failed / run_completed events, so a browser
        following or replaying it sees it end.
        """
        recovered = self.repository.fail_unfinished_runs(INTERRUPTED_ERROR)
        for run, steps in recovered:
            recorder = RunRecorder(self.repository, run.id, WORKFLOW)
            recorder.run_interrupted(run, steps)
        if recovered:
            logger.warning("Marked %d interrupted run(s) as failed", len(recovered))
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
            ctx.recorder.awaiting_approval(request["node_id"], request)
            return RunOutcome(run_id, RunStatus.AWAITING_APPROVAL, approval_request=request)

        status, error = _final_status(state)
        insight: InsightOutput | None = state.get("insight")
        return self._finish(ctx, status, insight=insight, error=error)

    def _finish(
        self, ctx: WorkflowContext, status: RunStatus, *, insight: InsightOutput | None = None, error: str | None = None
    ) -> RunOutcome:
        with self._lock:
            self._paused.pop(ctx.run_id, None)
        final = insight.model_dump(mode="json") if insight and insight.payload else None
        ctx.recorder.run_finished(status, final_result=final, error=error)
        return RunOutcome(ctx.run_id, status, result=insight, error=error)

    def _default_llm(self, model: str, budget: TokenBudget, observer: Callable[[LlmCall], None]) -> StructuredLlm:
        return LlmClient(create_chat_model(self.settings, model), budget, model_name=model, observer=observer)


def create_checkpointer() -> BaseCheckpointSaver:
    """In-memory checkpoints that may contain only the workflow's own state types."""
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES))


def _config(run_id: UUID) -> dict:
    return {"configurable": {"thread_id": str(run_id)}}


def _approval_requests(snapshot) -> list[dict]:
    return [interrupt.value for interrupt in snapshot.interrupts]


def _final_status(state: WorkflowState) -> tuple[RunStatus, str | None]:
    insight = state.get("insight")
    if insight is not None:
        if insight.status is AgentStatus.COMPLETED:
            return RunStatus.COMPLETED, None
        if insight.status is AgentStatus.NEEDS_REVIEW:
            return RunStatus.NEEDS_REVIEW, insight.error
        return RunStatus.FAILED, insight.error
    errors = [state[node].error for node in ("orchestrator", "sql_analysis") if node in state and state[node].error]
    error = errors[-1] if errors else "The run ended without an answer."
    return (RunStatus.REJECTED if state.get("sql_rejected") else RunStatus.FAILED), error
