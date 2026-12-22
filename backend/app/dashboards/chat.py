"""DashboardChat: questions about a dashboard, and offers of new analyses.

    question -> the cards and the results behind them (context.py) -> agent.decide (one LLM call)
      answer / clarify  recorded with what it rests on and the check of its numbers
      offer_analysis    recorded as an offer: title, brief and data source. Nothing starts.
      yes to an offer   the button (accept_offer, no LLM call) or a "yes" in words:
                        a new analysis with its own page, where a person approves its plan and SQL

A dashboard has one chat, created by its first question. The dashboard itself never changes
here: the new analysis remembers the dashboard, its page offers "Add to <dashboard>", and
the chat knows its result as soon as it is there.
"""

import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.agents.number_check import check_text
from app.chat.base import (
    BY_BUTTON,
    LlmFactory,
    OfferNotOpenError,
    RecordedChat,
    RetryNotPossibleError,
    current_messages,
    is_open,
    open_offer,
)
from app.config import Settings
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import Analysis, AnalysisMessage, RunNotFoundError, RunRepository

from .agent import NODE, DashboardDecision, decide
from .context import ChatBasis, read_dashboard
from .filtering import DashboardFilters
from .models import ActiveFilters
from .service import DashboardService

logger = logging.getLogger(__name__)

SOURCE_REMOVED = "The data source of this analysis was removed, so it cannot start."


class DashboardEmptyError(Exception):
    """There is nothing on the dashboard to ask about."""


class DashboardChat(RecordedChat):
    nodes = (NODE,)

    def __init__(self, settings: Settings, repository: RunRepository, dashboards: DashboardService,
                 datasets: DatasetCatalog, start_run: Callable[[UUID], None], llm_factory: LlmFactory | None = None,
                 filters: DashboardFilters | None = None):
        super().__init__(settings, repository, llm_factory)
        self.dashboards = dashboards
        self.datasets = datasets
        self.start_run = start_run
        self.filters = filters
        self._active: ActiveFilters | None = None  # of the question that is being answered: one chat object per request

    # Unknown or deleted dashboards: DashboardNotFoundError.

    def messages(self, dashboard_id: UUID) -> list[AnalysisMessage]:
        """The chat, oldest first. Empty when nobody asked anything yet."""
        chat = self._chat_of(dashboard_id)
        return self.repository.list_messages(chat.id) if chat else []

    def ask(self, dashboard_id: UUID, text: str, edit_of: int | None = None,
            active: ActiveFilters | None = None) -> list[AnalysisMessage]:
        """Record a question and its answer. active: the filters the page has now (None: the saved ones).

        Raises DashboardEmptyError and EditNotPossibleError.
        """
        self._active = active
        dashboard = self.repository.get_dashboard(dashboard_id)
        if dashboard.card_count == 0:
            raise DashboardEmptyError("This dashboard is empty. Add a chart first, then ask about it.")
        return self.reply(self.repository.open_dashboard_chat(dashboard).id, text, edit_of=edit_of)

    def retry(self, dashboard_id: UUID, message_id: int, active: ActiveFilters | None = None) -> AnalysisMessage:
        """Answer the question behind the newest error again. Raises RetryNotPossibleError."""
        self._active = active
        chat = self._chat_of(dashboard_id)
        if chat is None:
            raise RetryNotPossibleError("There is nothing to try again.")
        return self.retry_message(chat.id, message_id)

    def accept_offer(self, dashboard_id: UUID, message_id: int) -> list[AnalysisMessage]:
        """The "Start new analysis" button of an offer. No LLM call. Raises OfferNotOpenError."""
        chat = self._chat_of(dashboard_id)
        messages = current_messages(self.repository.list_messages(chat.id)) if chat else []
        offer = next((m for m in messages if m.id == message_id), None)
        if offer is None or not is_open(offer, messages):
            raise OfferNotOpenError("This offer is not open any more.")
        if not self._can_analyse(offer.details["dataset"]):
            raise OfferNotOpenError(SOURCE_REMOVED)
        question = self.repository.add_message(chat.id, "user", "question", "Yes, start the analysis.",
                                               details=BY_BUTTON)
        reply = "The analysis has started on its own page. You approve its plan there."
        return [question, self._start_analysis(chat, offer, reply, None, self.settings.llm_model)]

    # -- how RecordedChat answers --------------------------------------------------------

    def _ready(self, chat_id: UUID) -> tuple[Analysis, ChatBasis]:
        chat = self.repository.get_analysis(chat_id, kind="dashboard")
        if chat is None or chat.for_dashboard_id is None:
            raise RunNotFoundError(f"Dashboard chat {chat_id} not found.")
        if self._active is not None and self.filters is not None:
            view = self.filters.view(chat.for_dashboard_id, self._active)
        else:
            view = self.dashboards.view(chat.for_dashboard_id)
        return chat, read_dashboard(view, self.repository, self.datasets)

    def _answer(self, chat: Analysis, basis: ChatBasis, history: list[AnalysisMessage], text: str,
                shown: object) -> AnalysisMessage:
        model = self.settings.llm_model
        offer = open_offer(history)
        context = f"{basis.text}\n\n{_offer_text(offer)}"
        llm, decision = self._ask(chat.id, model, lambda llm: decide(
            llm, context, [(m.role, m.content) for m in history], text))
        if isinstance(decision, AnalysisMessage):
            return decision  # the recorded error

        logger.info("Chat of dashboard %s: %s", chat.for_dashboard_id, decision.action)
        if decision.action == "start_analysis" and offer is not None:
            if not self._can_analyse(offer.details["dataset"]):
                return self._record(chat.id, "answer", SOURCE_REMOVED, llm, model)
            return self._start_analysis(chat, offer, decision.reply, llm, model)
        if decision.action in ("offer_analysis", "start_analysis"):
            return self._offer(chat, basis, decision, text, llm, model)
        kind = "answer" if decision.action == "answer" else "clarification"
        return self._record(chat.id, kind, decision.reply, llm, model,
                            details=_evidence(basis, decision, decision.reply, text))

    # -- internals -------------------------------------------------------------------------

    def _chat_of(self, dashboard_id: UUID) -> Analysis | None:
        self.repository.get_dashboard(dashboard_id)
        return self.repository.get_dashboard_chat(dashboard_id)

    def _can_analyse(self, dataset: str) -> bool:
        try:
            self.datasets.get(dataset)
        except UnknownDatasetError:  # an uploaded file that was removed after the offer
            return False
        return True

    def _offer(self, chat: Analysis, basis: ChatBasis, decision: DashboardDecision, text: str, llm,
               model: str) -> AnalysisMessage:
        """Record an offer. Its data source must be one of the dashboard's; the code never picks among several."""
        if not basis.datasets:
            return self._record(chat.id, "answer", "This needs a new analysis, but the data behind this dashboard was "
                                "removed. Upload the file again, then start a new analysis.", llm, model)
        dataset = (decision.dataset or "").strip()
        if dataset not in basis.datasets:
            if len(basis.datasets) > 1:
                names = ", ".join(basis.datasets.values())
                return self._record(chat.id, "clarification",
                                    f"This needs a new analysis. Which data source should it use: {names}?", llm, model)
            [dataset] = basis.datasets
        reply = decision.reply
        if decision.action == "start_analysis":  # it says "started", but nobody agreed to anything yet
            reply = "This needs a new analysis. Shall I start it?"
        brief = (decision.brief or "").strip()
        if len(brief) < 3:  # the model forgot it: the user's own words, with the dashboard they were looking at
            brief = f"{text} (asked about the dashboard {basis.title})"
        return self._record(chat.id, "offer", reply, llm, model, details={
            "title": (decision.title or "").strip() or None, "brief": brief, "dataset": dataset,
            "dataset_name": basis.datasets[dataset], **_evidence(basis, decision, reply, text)})

    def _start_analysis(self, chat: Analysis, offer: AnalysisMessage, reply: str, llm, model: str) -> AnalysisMessage:
        """The offered analysis, exactly as it was offered, and the message that leads to it."""
        brief, dataset = offer.details["brief"], offer.details["dataset"]
        analysis, run = self.repository.create_analysis(
            brief, model, dataset, title=offer.details.get("title"), for_dashboard_id=chat.for_dashboard_id)
        message = self._record(chat.id, "new_analysis", reply, llm, model, details={
            "analysis_id": str(analysis.id), "title": analysis.title, "brief": brief,
            "dataset_name": offer.details.get("dataset_name"), "offer": offer.id})
        self.start_run(run.id)
        return message


def _evidence(basis: ChatBasis, decision: DashboardDecision, reply: str, text: str) -> dict[str, Any]:
    """What a reply rests on (its sources that exist), and the check of its numbers.

    No source counts as "cited" in the check: a number must be listed somewhere. With
    citations it would also accept the difference of any two numbers, which among the
    hundreds of a dashboard proves nothing.
    """
    named = dict.fromkeys(name.strip().lower() for name in decision.sources)
    check = check_text(reply, basis.metrics, basis.queries, cited=["dashboard"],
                       ignore_text=f"{text}\n{basis.written}")
    return {"sources": [basis.sources[name] for name in named if name in basis.sources],
            "number_check": check.model_dump(exclude={"finding"})}


def _offer_text(offer: AnalysisMessage | None) -> str:
    """What a "yes" of the user would start now."""
    if offer is None:
        return "## Open offer\nNone: start_analysis is not possible."
    details = offer.details
    return (f"## Open offer (start_analysis is possible)\n{details.get('title') or 'New analysis'} "
            f"(data source {details['dataset']}): {details['brief']}")
