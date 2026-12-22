"""What every chat of the app shares: recorded messages, editing, trying again, the token budget.

A chat is a row of app.analyses with messages. A subclass says what the question is
about (_ready) and how to answer it (_answer): AnalystChat for an analysis
(service.py), DashboardChat for a day of a dashboard (app/dashboards/chat.py).
"""

import logging
from collections.abc import Callable
from typing import Any, TypeVar
from uuid import UUID

from app.config import Settings
from app.history import Analysis, AnalysisMessage, RunRepository
from app.llm import LlmError, StructuredLlm, TokenBudget, TokenUsage, create_llm_client
from app.public_errors import internal_error

logger = logging.getLogger(__name__)

HISTORY_MESSAGES = 6  # earlier messages the agent sees; the numbers themselves are always in the context
BY_BUTTON = {"button": True}  # details of a question that a button wrote

LlmFactory = Callable[[str, TokenBudget], StructuredLlm]
Decision = TypeVar("Decision")


class OfferNotOpenError(Exception):
    """The message is not an open offer of this chat (no offer, or already taken)."""


class RetryNotPossibleError(Exception):
    """There is nothing to try again: the message is not the newest error, or the run cannot continue."""


class EditNotPossibleError(Exception):
    """Only the newest question can be edited, and only one written by the user (not by a button)."""


class RecordedChat:
    """One message in, the recorded question and answer out."""

    nodes: tuple[str, ...]  # the names of its LLM calls, whose tokens a message counts

    def __init__(self, settings: Settings, repository: RunRepository, llm_factory: LlmFactory | None = None):
        self.settings = settings
        self.repository = repository
        self._llm_factory = llm_factory or (lambda model, budget: create_llm_client(settings, model, budget))

    # -- what a subclass provides ------------------------------------------------------

    def _ready(self, chat_id: UUID) -> tuple[Analysis, Any]:
        """The chat and what its answers rest on. Raises when it cannot answer now."""
        raise NotImplementedError

    def _answer(self, chat: Analysis, basis: Any, history: list[AnalysisMessage], text: str,
                shown: Any) -> AnalysisMessage:
        """Decide what to do with the question `text`, do it, and record the answer."""
        raise NotImplementedError

    def _repeat_button(self, chat: Analysis, basis: Any, error: AnalysisMessage) -> AnalysisMessage | None:
        """Try again what a button started; None: the error answered a question in words."""
        return None

    # -- shared --------------------------------------------------------------------------

    def reply(self, chat_id: UUID, text: str, shown: Any = None, edit_of: int | None = None) -> list[AnalysisMessage]:
        """Record the user's message and the agent's answer (in that order) and return both.

        shown: what the user has open on screen (what "this chart" means): the run whose tab is
        open, or the branch chosen on a dashboard. edit_of: the newest question, which `text`
        replaces. Raises what _ready raises, and EditNotPossibleError.
        """
        chat, basis = self._ready(chat_id)
        history = current_messages(self.repository.list_messages(chat_id))
        if edit_of is not None:
            asked = last_question(history)
            if asked is None or history[asked].id != edit_of or (history[asked].details or {}).get("button"):
                raise EditNotPossibleError("Only your newest question can be edited.")
            history = history[:asked]
        history = history[-HISTORY_MESSAGES:]
        question = self.repository.add_message(chat_id, "user", "question", text,
                                               details={"edit_of": edit_of} if edit_of is not None else None)
        return [question, self._answer(chat, basis, history, text, shown)]

    def retry_message(self, chat_id: UUID, message_id: int, shown: Any = None) -> AnalysisMessage:
        """Answer the question behind an error again, e.g. after a rate limit; returns the new answer.

        Only the newest message can be tried again. Raises what _ready raises, and RetryNotPossibleError.
        """
        chat, basis = self._ready(chat_id)
        messages = current_messages(self.repository.list_messages(chat_id))
        error = messages[-1] if messages else None
        if error is None or error.id != message_id or error.kind != "error" or error.run_id is not None:
            raise RetryNotPossibleError("Only the newest message can be tried again, when it is an error.")
        asked = last_question(messages)
        if asked is None:
            raise RetryNotPossibleError("The question of this error was not found.")
        repeated = self._repeat_button(chat, basis, error)
        if repeated is not None:
            return repeated
        history = messages[max(0, asked - HISTORY_MESSAGES):asked]
        return self._answer(chat, basis, history, messages[asked].content, shown)

    def _ask(self, chat_id: UUID, model: str, decide_with: Callable[[StructuredLlm], Decision]
             ) -> tuple[StructuredLlm | None, Decision | AnalysisMessage]:
        """The LLM's decision; when there is none, the error message recorded in the chat."""
        llm = None
        try:
            llm = self._llm_factory(model, self._budget())
            return llm, decide_with(llm)
        except LlmError as exc:  # written for users, e.g. "Daily token limit ... is reached."
            logger.warning("Chat %s got no answer: %s", chat_id, exc)
            return llm, self._record(chat_id, "error", f"I could not answer: {exc}", llm, model)
        except Exception as exc:
            message = internal_error(logger, "The analyst could not answer because of an internal error", exc,
                                     log_message=f"Chat {chat_id} failed")
            return llm, self._record(chat_id, "error", message, llm, model)

    def _budget(self) -> TokenBudget:
        return TokenBudget(
            max_tokens_per_run=self.settings.llm_max_tokens_per_run,
            daily_token_limit=self.settings.llm_daily_token_limit,
            used_today=self.repository.tokens_used_today(),
        )

    def _record(self, chat_id: UUID, kind: str, content: str, llm, model: str, *,
                run_id: UUID | None = None, details: dict | None = None) -> AnalysisMessage:
        usage = sum((llm.usage_for(node) for node in self.nodes), TokenUsage()) if llm is not None else TokenUsage()
        return self.repository.add_message(
            chat_id, "assistant", kind, content, run_id=run_id, details=details,
            model=getattr(llm, "model_name", model), tokens=(usage.input_tokens, usage.output_tokens),
        )


def current_messages(messages: list[AnalysisMessage]) -> list[AnalysisMessage]:
    """The chat without what an edit replaced: the old question and all that followed it."""
    current: list[AnalysisMessage] = []
    for message in messages:
        edited = (message.details or {}).get("edit_of")
        if edited is not None:
            start = next((i for i, m in enumerate(current) if m.id == edited), len(current))
            current = current[:start]
        current.append(message)
    return current


def last_question(messages: list[AnalysisMessage]) -> int | None:
    """The index of the newest message of the user."""
    return next((i for i in range(len(messages) - 1, -1, -1) if messages[i].role == "user"), None)


def is_open(offer: AnalysisMessage, messages: list[AnalysisMessage]) -> bool:
    """Whether nobody took this offer yet."""
    return offer.kind == "offer" and not any((m.details or {}).get("offer") == offer.id for m in messages)


def open_offer(history: list[AnalysisMessage]) -> AnalysisMessage | None:
    """The offer the user answers now: the last assistant message, when it is an offer not taken yet."""
    last = next((m for m in reversed(history) if m.role == "assistant"), None)
    return last if last is not None and is_open(last, history) else None
