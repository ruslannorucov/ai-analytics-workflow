"""LlmClient: structured LLM calls with the budget guard and token accounting.

Model fallback: a client can hold fallback models. When the provider answers
that the current model is overloaded (503) or out of quota (429), even after the
SDK's own retries, the same call is sent to the next model, and the client stays
on that model for the rest of the run (no second wait on a busy model). The
observer is told (LlmFallback), so the switch is visible in the run's events.
When every model is busy, the error names the one that is free again first
(limits.py tells a limit per minute from a used up day).
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from app.cancellation import CancelToken, RunCancelledError
from app.public_errors import internal_error

from .budget import TokenBudget, TokenUsage
from .errors import LlmCallError, LlmError, LlmOutputError
from .limits import ProviderLimit, provider_limit

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class StructuredLlm(Protocol):
    """What agents need from an LLM. Tests pass a fake with the same two methods."""

    def structured(self, node: str, schema: type[T], *, system: str, user: str) -> T: ...

    def usage_for(self, node: str) -> TokenUsage: ...


@dataclass(frozen=True)
class LlmCall:
    """One finished provider call, reported to the observer (logs, run events)."""

    node: str
    model: str
    schema: str
    usage: TokenUsage
    duration_ms: int
    valid: bool


@dataclass(frozen=True)
class LlmFallback:
    """The client switched to the next model because the current one is busy or out of quota."""

    node: str
    from_model: str
    to_model: str
    reason: str  # ProviderLimit.reason, e.g. "overloaded (503)" or "out of its daily quota (429)"


class LlmClient:
    def __init__(
        self,
        chat_model: BaseChatModel,
        budget: TokenBudget,
        *,
        model_name: str,
        max_attempts: int = 2,
        observer: Callable[[LlmCall | LlmFallback], None] | None = None,
        fallbacks: Sequence[tuple[str, BaseChatModel]] = (),
    ):
        self._models: list[tuple[str, BaseChatModel]] = [(model_name, chat_model), *fallbacks]
        self._active = 0  # index of the model in use; moves forward on a fallback, never back
        self._limits: list[tuple[str, ProviderLimit]] = []  # what each busy model answered
        self.budget = budget
        self.max_attempts = max_attempts
        self._observer = observer

    @property
    def model_name(self) -> str:
        """The model calls go to now (the run's model, or a fallback after a switch)."""
        return self._models[self._active][0]

    def structured(self, node: str, schema: type[T], *, system: str, user: str) -> T:
        """Ask the model for an instance of `schema`, validated by Pydantic.

        The provider receives the JSON schema of the model (Field descriptions
        included) and must answer in that shape. When the answer does not
        validate, the model sees the validation error and gets one more try.
        """
        messages: list[BaseMessage] = [SystemMessage(system), HumanMessage(user)]
        error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            self.budget.check()  # raises BudgetExceededError before spending anything
            started = time.perf_counter()
            answer = self._invoke(node, schema, messages)
            raw: AIMessage = answer["raw"]
            usage = TokenUsage.from_metadata(raw.usage_metadata)
            self.budget.record(node, usage)
            parsed, error = answer["parsed"], answer["parsing_error"]
            valid = parsed is not None and error is None
            self._report(LlmCall(node, self.model_name, schema.__name__, usage, _ms(started), valid))
            if valid:
                return parsed
            logger.warning("%s answer for %s did not match %s (attempt %d): %s",
                           self.model_name, node, schema.__name__, attempt, error)
            messages = [
                *messages,
                raw,
                HumanMessage(
                    f"Your answer did not match the required {schema.__name__} schema: {_short(error)}. "
                    "Answer again with valid JSON for the same schema."
                ),
            ]
        logger.error("%s gave no valid %s for %s after %d attempts: %s",
                     self.model_name, schema.__name__, node, self.max_attempts, _short(error))
        raise LlmOutputError(
            f"{self.model_name} did not answer in the required format ({schema.__name__}) "
            f"after {self.max_attempts} attempts. Try again or use another model."
        )

    def usage_for(self, node: str) -> TokenUsage:
        return self.budget.usage_for(node)

    def _invoke(self, node: str, schema: type[T], messages: list[BaseMessage]) -> dict:
        """One provider call, moving on to the next model while the current one is busy."""
        while True:
            name, chat_model = self._models[self._active]
            runnable = chat_model.with_structured_output(schema, method="json_schema", include_raw=True)
            try:
                return runnable.invoke(messages)
            except Exception as exc:  # provider SDKs raise many types; the run needs one
                limit = provider_limit(exc)
                if limit is None:
                    raise LlmCallError(internal_error(logger, f"The {name} call failed", exc,
                                                      log_message=f"{name} call for {node} failed")) from exc
                self._limits.append((name, limit))
                if self._active + 1 >= len(self._models):
                    logger.warning("%s is %s for %s: %s", name, limit.reason, node, _short(exc))
                    # The next try starts with the first model again, so the first one free counts
                    # (of two with the same limit, the one asked last).
                    model, soonest = min(reversed(self._limits), key=lambda item: item[1].order)
                    raise LlmCallError(soonest.message(model)) from exc
                self._active += 1
                fallback = LlmFallback(node, name, self.model_name, limit.reason)
                logger.warning("%s is %s for %s; switching to %s: %s",
                               name, limit.reason, node, self.model_name, _short(exc))
                if self._observer is not None:
                    self._observer(fallback)

    def _report(self, call: LlmCall) -> None:
        logger.info("LLM %s -> %s for %s: %d tokens (%d in, %d out) in %d ms",
                    call.model, call.schema, call.node, call.usage.total_tokens,
                    call.usage.input_tokens, call.usage.output_tokens, call.duration_ms)
        if self._observer is not None:
            self._observer(call)


class CancellableLlm:
    """The LLM of a run that a person can stop: no new call once the stop was asked for.

    A call that is already on its way cannot be taken back. It finishes, its tokens
    are counted (the provider bills them), and its answer is dropped.
    """

    def __init__(self, llm: StructuredLlm, cancel: CancelToken):
        self._llm = llm
        self._cancel = cancel

    def structured(self, node: str, schema: type[T], *, system: str, user: str) -> T:
        self._cancel.check()
        try:
            answer = self._llm.structured(node, schema, system=system, user=user)
        except LlmError as exc:
            if self._cancel.requested:  # stopped while waiting: the error does not matter any more
                raise RunCancelledError("The run was stopped.") from exc
            raise
        self._cancel.check()
        return answer

    def usage_for(self, node: str) -> TokenUsage:
        return self._llm.usage_for(node)


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _short(error: Exception | None) -> str:
    text = str(error) if error else "no structured answer"
    return " ".join(text.split())[:1500]  # long enough for the quota details of a 429
