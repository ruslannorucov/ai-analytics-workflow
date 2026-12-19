"""WorkflowRunner: starts runs, pauses them for SQL approval and resumes them.

    runner = WorkflowRunner(settings, data_source, repository)
    outcome = runner.submit("Why did delivery delays increase?")
    if outcome.status is RunStatus.AWAITING_APPROVAL:
        print(outcome.approval_request["queries"])
        outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))

The LangGraph thread id is the run id, so the checkpoints of a run belong to its
row in app.runs.

Checkpointer: InMemorySaver keeps paused runs in this process's memory. That is
enough while the terminal script or one API process drives the runs; a paused run
is lost when the process stops. A database checkpointer
(langgraph-checkpoint-postgres) can replace it without changing the agents.
"""

import logging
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
from app.llm import LlmCall, LlmClient, StructuredLlm, TokenBudget, create_chat_model
from app.models.agent_outputs import AgentStatus, InsightOutput
from app.models.enums import RunStatus

from .definition import WORKFLOW
from .graph import WorkflowContext, build_workflow_graph
from .recorder import RunRecorder

logger = logging.getLogger(__name__)

#: Creates the LLM of one run: (model name, budget, observer) -> StructuredLlm.
LlmFactory = Callable[[str, TokenBudget, Callable[[LlmCall], None]], StructuredLlm]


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
        self._active: dict[UUID, WorkflowContext] = {}  # paused runs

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
        budget = TokenBudget(
            max_tokens_per_run=self.settings.llm_max_tokens_per_run,
            daily_token_limit=self.settings.llm_daily_token_limit,
            used_today=self.repository.tokens_used_today(),
        )
        recorder = RunRecorder(self.repository, run_id, WORKFLOW)
        ctx = WorkflowContext(
            run_id=run_id,
            llm=self._llm_factory(run.model, budget, recorder.llm_call),
            data_source=self.data_source,
            activity=recorder,
            recorder=recorder,
            sql_approval_mode=self.settings.sql_approval_mode,
            sql_max_attempts=self.settings.sql_max_attempts,
        )
        recorder.run_started(run.question, run.model)
        return self._drive(ctx, {"question": run.question})

    def resume(self, run_id: UUID, decision: ApprovalDecision) -> RunOutcome:
        """Continue a paused run with the reviewer's decision."""
        ctx = self._active.get(run_id)
        snapshot = self.graph.get_state(_config(run_id), subgraphs=True) if ctx else None
        requests = _approval_requests(snapshot) if snapshot else []
        if ctx is None or not requests:
            raise RunNotResumableError(f"Run {run_id} is not waiting for approval in this process.")
        ctx.recorder.approval_received(requests[0]["node_id"], decision.approved, decision.feedback)
        return self._drive(ctx, Command(resume=decision.model_dump()))

    # -- internals -----------------------------------------------------------------------

    def _drive(self, ctx: WorkflowContext, graph_input: Any) -> RunOutcome:
        run_id = ctx.run_id
        try:
            state: dict = self.graph.invoke(graph_input, _config(run_id), context=ctx)
        except Exception as exc:  # a failure outside the agents (they turn their own errors into results)
            logger.exception("Run %s crashed", run_id)
            return self._finish(ctx, RunStatus.FAILED, error=f"Unexpected error ({type(exc).__name__}): {exc}"[:500])

        interrupts = state.get("__interrupt__")
        if interrupts:
            request = interrupts[0].value
            self._active[run_id] = ctx
            ctx.recorder.awaiting_approval(request["node_id"], request)
            return RunOutcome(run_id, RunStatus.AWAITING_APPROVAL, approval_request=request)

        status, error = _final_status(state)
        insight: InsightOutput | None = state.get("insight")
        return self._finish(ctx, status, insight=insight, error=error)

    def _finish(
        self, ctx: WorkflowContext, status: RunStatus, *, insight: InsightOutput | None = None, error: str | None = None
    ) -> RunOutcome:
        self._active.pop(ctx.run_id, None)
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
