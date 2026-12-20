"""LlmClient: structured LLM calls with the budget guard and token accounting.

Model fallback: a client can hold fallback models. When the provider answers
that the current model is overloaded (503) or out of quota (429), even after the
SDK's own retries, the same call is sent to the next model, and the client stays
on that model for the rest of the run (no second wait on a busy model). The
observer is told (LlmFallback), so the switch is visible in the run's events.
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from app.public_errors import internal_error

from .budget import TokenBudget, TokenUsage
from .errors import LlmCallError, LlmOutputError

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
    reason: str  # "overloaded (503)" or "quota or rate limit (429)"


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
                busy = _busy_reason(exc)
                if busy is None or self._active + 1 >= len(self._models):
                    raise LlmCallError(_describe_provider_error(name, node, exc)) from exc
                self._active += 1
                fallback = LlmFallback(node, name, self.model_name, busy)
                logger.warning("%s is %s for %s; switching to %s: %s", name, busy, node, self.model_name, _short(exc))
                if self._observer is not None:
                    self._observer(fallback)

    def _report(self, call: LlmCall) -> None:
        logger.info("LLM %s -> %s for %s: %d tokens (%d in, %d out) in %d ms",
                    call.model, call.schema, call.node, call.usage.total_tokens,
                    call.usage.input_tokens, call.usage.output_tokens, call.duration_ms)
        if self._observer is not None:
            self._observer(call)


def _busy_reason(exc: Exception) -> str | None:
    """Why another model may succeed where this one failed, or None when it would not help."""
    text = f" {exc}"
    if "RESOURCE_EXHAUSTED" in text or " 429" in text:
        return "out of quota or rate limited (429)"
    if "UNAVAILABLE" in text or " 503" in text:
        return "overloaded (503)"
    return None


def _describe_provider_error(model: str, node: str, exc: Exception) -> str:
    """A short message for the UI; the full provider error stays in the server log."""
    text = str(exc)
    if "RESOURCE_EXHAUSTED" in text or " 429" in f" {text}":
        logger.warning("%s quota or rate limit for %s: %s", model, node, _short(exc))
        return f"{model}: the provider's quota or rate limit is reached (429). Try again later or use another model."
    if "UNAVAILABLE" in text or " 503" in f" {text}":
        logger.warning("%s overloaded for %s: %s", model, node, _short(exc))
        return f"{model}: the provider is overloaded (503). Try again in a few minutes."
    return internal_error(logger, f"The {model} call failed", exc, log_message=f"{model} call for {node} failed")


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _short(error: Exception | None) -> str:
    text = str(error) if error else "no structured answer"
    return " ".join(text.split())[:400]
