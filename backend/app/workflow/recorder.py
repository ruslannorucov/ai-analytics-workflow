"""RunRecorder: writes what happens in a run to the run history.

The graph calls it when a node starts and finishes, when the run pauses for
approval and when it ends; the agents call log(). Each call updates the
app.runs / app.run_steps rows and appends an event to app.run_events. The events
are the single source of truth for the UI: Phase 5 streams them, Phase 6 draws
node states from them, and past runs can be replayed from them.
"""

import logging
from typing import Any, Literal
from uuid import UUID

from app.history import Run, RunRepository, RunStep
from app.llm import LlmCall, ModelPrice, TokenUsage
from app.models.agent_outputs import AgentResult
from app.models.enums import FINAL_STEP_STATUSES, RunStatus, StepStatus

from .definition import WorkflowDefinition, WorkflowEdge
from .events import EventType

logger = logging.getLogger("app.workflow.run")


class RunRecorder:
    def __init__(
        self,
        repository: RunRepository,
        run_id: UUID,
        definition: WorkflowDefinition,
        price: ModelPrice | None = None,
    ):
        self.repository = repository
        self.run_id = run_id
        self.definition = definition
        self.price = price  # of the run's model, for its cost estimate
        self._open_steps: dict[str, int] = {}  # node id -> step id of the step still running or paused

    @classmethod
    def resumed(
        cls,
        repository: RunRepository,
        run_id: UUID,
        definition: WorkflowDefinition,
        steps: list[RunStep],
        price: ModelPrice | None = None,
    ) -> "RunRecorder":
        """A recorder for a run that continues in a new process: its open steps come from the history."""
        recorder = cls(repository, run_id, definition, price=price)
        recorder._open_steps = {step.node_id: step.id for step in steps if step.status not in FINAL_STEP_STATUSES}
        return recorder

    # -- run -----------------------------------------------------------------------------

    def run_started(self, question: str, model: str) -> None:
        self.repository.start_run(self.run_id)
        self._event(EventType.RUN_STARTED, None, {"question": question, "model": model})
        logger.info("Run %s started (model %s)", self.run_id, model)

    def run_finished(self, status: RunStatus, *, final_result: dict | None = None, error: str | None = None) -> None:
        for node_id, step_id in list(self._open_steps.items()):  # e.g. a crash outside an agent
            self.repository.finish_step(step_id, StepStatus.FAILED, error=error or "The run ended.")
            del self._open_steps[node_id]
        run = self.repository.finish_run(
            self.run_id, status, final_result=final_result, error=error, price=self.price
        )
        cost = run.cost_estimate_usd
        self._event(EventType.RUN_COMPLETED, None, {
            "status": status.value, "error": error, "duration_ms": run.duration_ms, "total_tokens": run.total_tokens,
            "cost_estimate_usd": float(cost) if cost is not None else None,
        })
        logger.info("Run %s finished: %s (%s tokens, cost estimate %s USD)",
                    self.run_id, status.value, run.total_tokens, cost if cost is not None else "unknown")

    def run_interrupted(self, run: Run, failed_steps: list[RunStep]) -> None:
        """Events for a run the repository already marked failed after a server stop."""
        for step in failed_steps:
            self._event(EventType.NODE_FAILED, step.node_id, {
                "status": step.status.value, "summary": f"{step.node_id} was interrupted.", "error": step.error,
                "tokens": step.prompt_tokens + step.completion_tokens, "output": None,
            })
        self._event(EventType.RUN_COMPLETED, None, {
            "status": run.status.value, "error": run.error, "duration_ms": run.duration_ms,
            "total_tokens": run.total_tokens,
        })

    # -- nodes ---------------------------------------------------------------------------

    def node_started(self, node_id: str, step_input: dict[str, Any]) -> None:
        if node_id in self._open_steps:
            return  # the node runs again after a pause; its step continues
        step = self.repository.start_step(self.run_id, node_id, input=step_input)
        self._open_steps[node_id] = step.id
        self._event(EventType.NODE_STARTED, node_id, {
            "label": self.definition.node(node_id).label, "attempt": step.attempt, "input": step_input,
        })

    def node_finished(self, node_id: str, result: AgentResult, status: StepStatus, usage: TokenUsage) -> None:
        step_id = self._open_steps.pop(node_id)
        output = result.model_dump(mode="json")
        self.repository.finish_step(
            step_id, status, output=output, error=result.error,
            prompt_tokens=usage.input_tokens, completion_tokens=usage.output_tokens,
        )
        failed = status in (StepStatus.FAILED, StepStatus.REJECTED)
        self._event(EventType.NODE_FAILED if failed else EventType.NODE_COMPLETED, node_id, {
            "status": status.value, "summary": result.summary, "error": result.error,
            "tokens": usage.total_tokens, "output": output,
        })
        logger.info("[%s] %s: %s", node_id, status.value, result.error or result.summary)

    def data_passed(self, edge: WorkflowEdge, result: AgentResult) -> None:
        self._event(EventType.DATA_PASSED, edge.source, {
            "edge_id": edge.id, "source": edge.source.value, "target": edge.target.value,
            "label": edge.label, "summary": result.summary,
        })

    # -- approval ------------------------------------------------------------------------

    def awaiting_approval(self, node_id: str, request: dict[str, Any], usage: TokenUsage = TokenUsage()) -> None:
        # The step's tokens so far are saved too: after a restart they still count.
        self.repository.set_step_status(
            self._open_steps[node_id], StepStatus.AWAITING_APPROVAL, tokens=(usage.input_tokens, usage.output_tokens)
        )
        self.repository.set_run_status(self.run_id, RunStatus.AWAITING_APPROVAL)
        self._event(EventType.AWAITING_APPROVAL, node_id, request)
        logger.info("[%s] waiting for SQL approval (%d queries)", node_id, len(request.get("queries", [])))

    def approval_received(self, node_id: str, approved: bool, feedback: str | None) -> None:
        self.repository.set_run_status(self.run_id, RunStatus.RUNNING)
        self.repository.set_step_status(self._open_steps[node_id], StepStatus.RUNNING)
        self._event(EventType.APPROVAL_RECEIVED, node_id, {"approved": approved, "feedback": feedback})

    # -- activity (agents) ---------------------------------------------------------------

    def log(self, node_id: str, message: str, level: Literal["info", "warning"] = "info", **data: Any) -> None:
        logger.log(logging.WARNING if level == "warning" else logging.INFO, "[%s] %s", node_id, message)
        self._event(EventType.LOG, node_id, {"level": level, "message": message, **data})

    def llm_call(self, call: LlmCall) -> None:
        """Observer of LlmClient: every model call becomes a log event with its token usage."""
        self.log(
            call.node,
            f"{call.model} answered in {call.duration_ms / 1000:.1f} s ({call.usage.total_tokens:,} tokens)"
            + ("" if call.valid else "; the answer did not match the schema"),
            level="info" if call.valid else "warning",
            model=call.model, input_tokens=call.usage.input_tokens, output_tokens=call.usage.output_tokens,
            duration_ms=call.duration_ms,
        )

    def _event(self, event_type: EventType, node_id: str | None, payload: dict[str, Any]) -> None:
        self.repository.append_event(self.run_id, event_type.value, node_id, payload)
