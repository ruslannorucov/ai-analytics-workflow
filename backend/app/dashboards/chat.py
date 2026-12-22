"""DashboardChat: questions about the numbers of a dashboard, and offers of new analyses.

    question -> the numbers on the dashboard (ChatBasis) -> agent.decide (one LLM call)
      answer / clarify  recorded with the check of its numbers against the dashboard
      offer_analysis    recorded as an offer: title and brief. Nothing starts.
      yes to an offer   the button (accept_offer, no LLM call) or a "yes" in words:
                        a new analysis with its own page, in the list of analyses

The dashboard never changes: every other number comes from a normal analysis, whose plan
and SQL a person approves.

No page uses it yet. It was built for the fixed daily dashboard; the chat of the dashboards
people build (dashboard step 3) gives it their cards as the basis.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from app.agents.number_check import check_text
from app.chat.base import BY_BUTTON, LlmFactory, OfferNotOpenError, RecordedChat, current_messages, is_open, open_offer
from app.config import Settings
from app.history import Analysis, AnalysisMessage, RunNotFoundError, RunRepository
from app.models.agent_outputs import Metric

from .agent import NODE, decide

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChatBasis:
    """What the answers rest on: the dashboard as the agent reads it, and every number on it."""

    title: str
    text: str
    numbers: list[Metric] = field(default_factory=list)


class DashboardChat(RecordedChat):
    nodes = (NODE,)

    def __init__(self, settings: Settings, repository: RunRepository, read: Callable[[Analysis], ChatBasis],
                 start_run: Callable[[UUID], None], llm_factory: LlmFactory | None = None):
        """read: the dashboard behind a chat, as it is now."""
        super().__init__(settings, repository, llm_factory)
        self.read = read
        self.start_run = start_run

    def accept_offer(self, chat_id: UUID, message_id: int) -> list[AnalysisMessage]:
        """The "Start new analysis" button of an offer. No LLM call. Raises OfferNotOpenError."""
        chat = self._chat(chat_id)
        messages = current_messages(self.repository.list_messages(chat.id))
        offer = next((m for m in messages if m.id == message_id), None)
        if offer is None or not is_open(offer, messages):
            raise OfferNotOpenError("This offer is not open any more.")
        question = self.repository.add_message(chat.id, "user", "question", "Yes, start the analysis.",
                                               details=BY_BUTTON)
        reply = "The analysis has started on its own page. You approve its plan there."
        return [question, self._start_analysis(chat, offer, reply, None, self.settings.llm_model)]

    # -- how RecordedChat answers --------------------------------------------------------

    def _ready(self, chat_id: UUID) -> tuple[Analysis, ChatBasis]:
        chat = self._chat(chat_id)
        return chat, self.read(chat)

    def _answer(self, chat: Analysis, basis: ChatBasis, history: list[AnalysisMessage], text: str,
                shown: object) -> AnalysisMessage:
        model = self.settings.llm_model
        offer = open_offer(history)
        context = f"{basis.text}\n{_offer_text(offer)}"
        llm, decision = self._ask(chat.id, model, lambda llm: decide(
            llm, context, [(m.role, m.content) for m in history], text))
        if isinstance(decision, AnalysisMessage):
            return decision  # the recorded error

        logger.info("Dashboard chat %s: %s", chat.id, decision.action)
        if decision.action == "start_analysis" and offer is not None:
            return self._start_analysis(chat, offer, decision.reply, llm, model)
        if decision.action in ("offer_analysis", "start_analysis"):
            title = (decision.title or "").strip() or None
            brief = (decision.brief or "").strip()
            details = {"title": title, "brief": brief if len(brief) >= 3 else self._brief_from(text, basis)}
            reply = decision.reply
            if decision.action == "start_analysis":  # it says "started", but nobody agreed to anything yet
                reply = "This needs a new analysis. Shall I start it?"
            return self._record(chat.id, "offer", reply, llm, model, details=details)

        # Nothing is "cited": a number must be on the dashboard. With citations the check would also
        # accept the difference of any two numbers, which among hundreds of them proves nothing.
        check = check_text(decision.reply, basis.numbers, [], cited=["dashboard"], ignore_text=text)
        kind = "answer" if decision.action == "answer" else "clarification"
        return self._record(chat.id, kind, decision.reply, llm, model,
                            details={"number_check": check.model_dump(exclude={"finding"})})

    # -- internals -------------------------------------------------------------------------

    def _chat(self, chat_id: UUID) -> Analysis:
        chat = self.repository.get_analysis(chat_id, kind="dashboard")
        if chat is None:
            raise RunNotFoundError(f"Dashboard chat {chat_id} not found.")
        return chat

    def _start_analysis(self, chat: Analysis, offer: AnalysisMessage, reply: str, llm, model: str) -> AnalysisMessage:
        """The offered analysis, exactly as it was offered, and the message that leads to it."""
        title, brief = offer.details.get("title"), offer.details["brief"]
        analysis, run = self.repository.create_analysis(
            brief, model, chat.dataset, title=title, dashboard=chat.dashboard, dashboard_day=chat.dashboard_day)
        message = self._record(chat.id, "new_analysis", reply, llm, model, details={
            "analysis_id": str(analysis.id), "title": analysis.title, "brief": brief, "offer": offer.id})
        self.start_run(run.id)
        return message

    @staticmethod
    def _brief_from(text: str, basis: ChatBasis) -> str:
        """When the model forgot the brief: the user's own words, with the dashboard they were looking at."""
        return f"{text} (asked about the dashboard {basis.title})"


def _offer_text(offer: AnalysisMessage | None) -> str:
    """What a "yes" of the user would start now."""
    if offer is None:
        return "## Open offer\nNone: start_analysis is not possible."
    return (f"## Open offer (start_analysis is possible)\n{offer.details.get('title') or 'New analysis'}: "
            f"{offer.details['brief']}")
