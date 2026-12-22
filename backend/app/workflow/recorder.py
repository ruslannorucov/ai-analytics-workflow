"""RunRecorder: writes what happens in a run to the run history.

The graph calls it when a node starts and finishes, when the run pauses for
approval and when it ends; the agents call log(). Each call updates the
app.runs / app.run_steps rows and appends an event to app.run_events. The events
are the single source of truth for the UI: Phase 5 streams them, Phase 6 draws
node states from them, and past runs can be replayed from them.
"""

import logging
from collections.abc import Callable
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from app.history import Run, RunRepository, RunStep
from app.llm import LlmCall, LlmFallback, ModelPrice, TokenUsage
from app.models.agent_outputs import AgentResult
from app.models.enums import FINAL_STEP_STATUSES, RunStatus, StepStatus

from .definition import WorkflowDefinition, WorkflowEdge
from .events import EventType

logger = logging.getLogger("app.workflow.run")


#: A step that ended with an output the next agent can work with.
_DONE = (StepStatus.COMPLETED, StepStatus.NEEDS_REVIEW)


class RunRecorder:
    def __init__(
        self,
        repository: RunRepository,
        run_id: UUID,
        definition: WorkflowDefinition,
        price: ModelPrice | None = None,
        *,
        model: str | None = None,
        price_of: Callable[[str], ModelPrice | None] | None = None,
    ):
        self.repository = repository
        self.run_id = run_id
        self.definition = definition
        self.price = price  # of the run's model, for its cost estimate
        self.model = model  # the run's model; calls on a fallback model are priced at that model's price
        self._price_of = price_of
        self._fallback_usage: dict[str, TokenUsage] = {}  # fallback model -> tokens it used in this process
        self._open_steps: dict[str, int] = {}  # node id -> step id of the step still running or paused
        self._touched: set[str] = set()  # nodes that started or were skipped in this run
        self.has_progress = False  # an agent finished its work: a run that ends without a result may continue after it
        self._ended = False  # an LLM call can still return after a stop: it is not logged then

    @classmethod
    def resumed(
        cls,
        repository: RunRepository,
        run_id: UUID,
        definition: WorkflowDefinition,
        steps: list[RunStep],
        price: ModelPrice | None = None,
        *,
        model: str | None = None,
        price_of: Callable[[str], ModelPrice | None] | None = None,
    ) -> "RunRecorder":
        """A recorder for a run that continues in a new process: its open steps come from the history."""
        recorder = cls(repository, run_id, definition, price=price, model=model, price_of=price_of)
        recorder._open_steps = {step.node_id: step.id for step in steps if step.status not in FINAL_STEP_STATUSES}
        recorder._touched = {step.node_id for step in steps}
        recorder.has_progress = any(step.status in _DONE for step in steps)
        return recorder

    # -- run -----------------------------------------------------------------------------

    def run_started(self, question: str, model: str) -> None:
        self.repository.start_run(self.run_id)
        self._event(EventType.RUN_STARTED, None, {"question": question, "model": model})
        logger.info("Run %s started (model %s)", self.run_id, model)

    def run_finished(
        self, status: RunStatus, *, final_result: dict | None = None, error: str | None = None,
        usage_for: Callable[[str], TokenUsage] | None = None, continue_from: str | None = None,
    ) -> None:
        """End the run. usage_for: the tokens a node used, for a step that is still open.
        continue_from: the node a new run could continue at (its progress was kept)."""
        self._ended = True
        cancelled = status is RunStatus.CANCELLED
        events: list[tuple[str, str | None, dict[str, Any]]] = []
        # One transaction: whoever sees the final status also finds the events that explain it.
        with self.repository.together():
            for node_id, step_id in self._open_steps.items():  # stopped, or a crash outside an agent
                step_status = StepStatus.CANCELLED if cancelled else StepStatus.FAILED
                usage = usage_for(node_id) if usage_for else TokenUsage()
                error_text = error or "The run ended."
                self.repository.finish_step(step_id, step_status, error=error_text,
                                            prompt_tokens=usage.input_tokens, completion_tokens=usage.output_tokens)
                events.append((EventType.NODE_FAILED.value, node_id, {
                    "status": step_status.value, "summary": "Stopped." if cancelled else f"{node_id} failed.",
                    "error": None if cancelled else error_text, "tokens": usage.total_tokens, "output": None,
                }))
            # Once the workflow has begun, every node ends in a final state and none stays "waiting".
            # A run that failed before its first node has no steps at all.
            untouched = [n for n in self.definition.nodes if n.id.value not in self._touched] if self._touched else []
            if untouched:
                self.repository.skip_steps(self.run_id, [node.id.value for node in untouched])
                reason = "The run was stopped before this step." if cancelled else "The run ended before this step."
                events += [(EventType.NODE_SKIPPED.value, node.id.value, {
                    "label": node.label, "status": StepStatus.SKIPPED.value, "summary": reason,
                }) for node in untouched]
            run = self.repository.finish_run(
                self.run_id, status, final_result=final_result, error=error, price=self.price,
                extra_cost=self._fallback_cost_difference(),
            )
            cost = run.cost_estimate_usd
            events.append((EventType.RUN_COMPLETED.value, None, {
                "status": status.value, "error": error, "duration_ms": run.duration_ms,
                "total_tokens": run.total_tokens, "cost_estimate_usd": float(cost) if cost is not None else None,
                "continue_from": continue_from,
            }))
            self.repository.append_events(self.run_id, events)
        self._open_steps.clear()
        logger.info("Run %s finished: %s (%s tokens, cost estimate %s USD)",
                    self.run_id, status.value, run.total_tokens, cost if cost is not None else "unknown")

    def cancel_requested(self) -> None:
        self._event(EventType.CANCEL_REQUESTED, None, {})
        logger.info("Run %s: stop requested", self.run_id)

    def run_interrupted(self, run: Run, failed_steps: list[RunStep], continue_from: str | None = None) -> None:
        """Events for a run the repository already marked failed after a server stop."""
        for step in failed_steps:
            self._event(EventType.NODE_FAILED, step.node_id, {
                "status": step.status.value, "summary": f"{step.node_id} was interrupted.", "error": step.error,
                "tokens": step.prompt_tokens + step.completion_tokens, "output": None,
            })
        self._event(EventType.RUN_COMPLETED, None, {
            "status": run.status.value, "error": run.error, "duration_ms": run.duration_ms,
            "total_tokens": run.total_tokens, "continue_from": continue_from,
        })

    # -- nodes ---------------------------------------------------------------------------

    def node_started(self, node_id: str, step_input: dict[str, Any]) -> None:
        if node_id in self._open_steps:
            return  # the node runs again after a pause; its step continues
        step = self.repository.start_step(self.run_id, node_id, input=step_input)
        self._open_steps[node_id] = step.id
        self._touched.add(node_id)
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
        self.has_progress = self.has_progress or status in _DONE
        self._event(EventType.NODE_FAILED if failed else EventType.NODE_COMPLETED, node_id, {
            "status": status.value, "summary": result.summary, "error": result.error,
            "tokens": usage.total_tokens, "output": output,
        })
        logger.info("[%s] %s: %s", node_id, status.value, result.error or result.summary)

    def nodes_reused(self, source: Run, steps: list[RunStep], approved: set[str], edges: list[WorkflowEdge]) -> None:
        """The first steps of a run that continues `source`: finished there, taken over without running again.

        steps: the finished steps of the source, in order; approved: nodes a person approved
        there; edges: where their outputs went. No tokens: the source run paid for them.
        """
        events: list[tuple[str, str | None, dict[str, Any]]] = []
        with self.repository.together():
            for old in steps:
                step = self.repository.start_step(self.run_id, old.node_id, input=old.input)
                self.repository.finish_step(step.id, old.status, output=old.output, error=old.error)
                self._touched.add(old.node_id)
                events.append((EventType.NODE_COMPLETED.value, old.node_id, {
                    "label": self.definition.node(old.node_id).label, "status": old.status.value,
                    "summary": (old.output or {}).get("summary"), "error": old.error, "tokens": 0,
                    "input": old.input, "output": old.output,
                    "reused_from": source.seq, "approved": old.node_id in approved,
                }))
                events += [(EventType.DATA_PASSED.value, edge.source.value, {
                    "edge_id": edge.id, "source": edge.source.value, "target": edge.target.value,
                    "label": edge.label, "summary": (old.output or {}).get("summary"),
                }) for edge in edges if edge.source.value == old.node_id]
            self.repository.append_events(self.run_id, events)
        self.has_progress = True
        logger.info("Run %s continues run %s after %s", self.run_id, source.id, steps[-1].node_id)

    def node_skipped(self, node_id: str, reason: str) -> None:
        """A node that will not run in this run: a step with status skipped, and its event."""
        if node_id in self._touched:
            return
        self._touched.add(node_id)
        self.repository.skip_step(self.run_id, node_id)
        self._event(EventType.NODE_SKIPPED, node_id, {
            "label": self.definition.node(node_id).label, "status": StepStatus.SKIPPED.value, "summary": reason,
        })

    def capability_gaps(self, node_id: str, gaps: list) -> None:
        """What the agent said the platform cannot do, stored for the product backlog (the agent logs each one)."""
        self.repository.add_capability_gaps(self.run_id, node_id, gaps)
        logger.info("[%s] %d capability gap(s) stored in the \"I can't do this\" log", node_id, len(gaps))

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
        what = {"sql_approval": "SQL approval", "plan_approval": "plan approval"}.get(request.get("kind"), "approval")
        logger.info("[%s] waiting for %s", node_id, what)

    def approval_received(self, node_id: str, approved: bool, feedback: str | None) -> None:
        self.repository.set_run_status(self.run_id, RunStatus.RUNNING)
        self.repository.set_step_status(self._open_steps[node_id], StepStatus.RUNNING)
        self._event(EventType.APPROVAL_RECEIVED, node_id, {"approved": approved, "feedback": feedback})

    # -- activity (agents) ---------------------------------------------------------------

    def log(self, node_id: str, message: str, level: Literal["info", "warning"] = "info", **data: Any) -> None:
        logger.log(logging.WARNING if level == "warning" else logging.INFO, "[%s] %s", node_id, message)
        self._event(EventType.LOG, node_id, {"level": level, "message": message, **data})

    def llm_call(self, call: LlmCall | LlmFallback) -> None:
        """Observer of LlmClient: every model call becomes a log event with its token usage,
        and a switch to a fallback model a warning."""
        if self._ended:
            return
        if isinstance(call, LlmFallback):
            self.log(call.node, f"{call.from_model} is {call.reason}; switched to {call.to_model} for the rest "
                     "of this run", level="warning", from_model=call.from_model, to_model=call.to_model)
            return
        if self.model and call.model != self.model:
            self._fallback_usage[call.model] = self._fallback_usage.get(call.model, TokenUsage()) + call.usage
        self.log(
            call.node,
            f"{call.model} answered in {call.duration_ms / 1000:.1f} s ({call.usage.total_tokens:,} tokens)"
            + ("" if call.valid else "; the answer did not match the schema"),
            level="info" if call.valid else "warning",
            model=call.model, input_tokens=call.usage.input_tokens, output_tokens=call.usage.output_tokens,
            duration_ms=call.duration_ms,
        )

    def late_usage(self, usage: TokenUsage) -> None:
        """An LLM call returned after the run was stopped: its tokens still count. Never raises."""
        try:
            self.repository.add_late_usage(self.run_id, usage.input_tokens, usage.output_tokens,
                                           self.price.cost(usage) if self.price else None)
            logger.info("Run %s: %d tokens of an LLM call that ended after the stop", self.run_id, usage.total_tokens)
        except Exception:  # nobody waits for this call any more
            logger.warning("Run %s: could not count the tokens of a late LLM call", self.run_id, exc_info=True)

    def _fallback_cost_difference(self) -> Decimal:
        """What the fallback calls cost more (or less) than the run's model would have.

        The run's estimate is its tokens x its model's price; this corrects it for the
        tokens a fallback model used. A model without a price adds no correction.
        """
        if self.price is None or self._price_of is None:
            return Decimal(0)
        difference = Decimal(0)
        for model, usage in self._fallback_usage.items():
            price = self._price_of(model)
            if price is None:
                logger.warning("No price for fallback model %s: run %s is priced at %s", model, self.run_id, self.model)
                continue
            difference += price.cost(usage) - self.price.cost(usage)
        return difference

    def _event(self, event_type: EventType, node_id: str | None, payload: dict[str, Any]) -> None:
        self.repository.append_event(self.run_id, event_type.value, node_id, payload)
