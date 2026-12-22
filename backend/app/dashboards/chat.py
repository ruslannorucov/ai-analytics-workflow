"""DashboardChat: questions about the numbers of one dashboard day.

    question -> the numbers of that day (its snapshot) -> agent.decide (one LLM call)
      answer / clarify  recorded with the check of its numbers against the dashboard
      offer_analysis    recorded as an offer: title and brief. Nothing starts.
      yes to an offer   the button (accept_offer, no LLM call) or a "yes" in words:
                        a new analysis with its own page, in the list of analyses

The dashboard never changes: every other number comes from a normal analysis, whose plan
and SQL a person approves. A day has one chat, so an answer always stands next to the
numbers it is about. It is a row of app.analyses with kind "dashboard" and no runs,
created by the first question. The analysis remembers the dashboard and the day.
"""

import datetime as dt
import logging
from collections.abc import Callable
from uuid import UUID

from app.agents.number_check import check_text
from app.chat.base import BY_BUTTON, LlmFactory, OfferNotOpenError, RecordedChat, current_messages, is_open, open_offer
from app.config import Settings
from app.history import Analysis, AnalysisMessage, RunNotFoundError, RunRepository
from app.models.agent_outputs import Metric

from .agent import NODE, decide
from .models import Breakdown, DashboardView, KpiValue, ScopeNumbers
from .service import DashboardService

logger = logging.getLogger(__name__)


class DashboardChat(RecordedChat):
    nodes = (NODE,)

    def __init__(self, settings: Settings, repository: RunRepository, dashboards: DashboardService,
                 start_run: Callable[[UUID], None], llm_factory: LlmFactory | None = None):
        super().__init__(settings, repository, llm_factory)
        self.dashboards = dashboards
        self.start_run = start_run

    # -- one dashboard day: raises UnknownDashboardError ---------------------------------

    def messages(self, dashboard_id: str, day: dt.date) -> list[AnalysisMessage]:
        """The chat of a day, oldest first; empty when nobody asked anything yet."""
        self.dashboards.find(dashboard_id)
        chat = self.repository.get_dashboard_chat(dashboard_id, day)
        return self.repository.list_messages(chat.id) if chat else []

    def ask(self, dashboard_id: str, day: dt.date, text: str, scope: str | None = None,
            edit_of: int | None = None) -> list[AnalysisMessage]:
        """The question and its answer. scope: the branch chosen on screen (None: all).

        Raises also DayNotAvailableError, DataSourceError and EditNotPossibleError.
        """
        view = self.dashboards.view(dashboard_id, day)  # before the chat exists: a wrong day creates nothing
        chat = self.repository.open_dashboard_chat(view.id, day, view.title, view.dataset)
        return self.reply(chat.id, text, scope, edit_of)

    def retry(self, dashboard_id: str, day: dt.date, message_id: int, scope: str | None = None) -> AnalysisMessage:
        """Answer the question behind the newest error again. Raises also RetryNotPossibleError."""
        return self.retry_message(self._chat(dashboard_id, day).id, message_id, scope)

    def accept_offer(self, dashboard_id: str, day: dt.date, message_id: int) -> list[AnalysisMessage]:
        """The "Start new analysis" button of an offer. No LLM call. Raises also OfferNotOpenError."""
        chat = self._chat(dashboard_id, day)
        messages = current_messages(self.repository.list_messages(chat.id))
        offer = next((m for m in messages if m.id == message_id), None)
        if offer is None or not is_open(offer, messages):
            raise OfferNotOpenError("This offer is not open any more.")
        question = self.repository.add_message(chat.id, "user", "question", "Yes, start the analysis.",
                                               details=BY_BUTTON)
        reply = "The analysis has started on its own page. You approve its plan there."
        return [question, self._start_analysis(chat, offer, reply, None, self.settings.llm_model)]

    # -- how RecordedChat answers --------------------------------------------------------

    def _ready(self, chat_id: UUID) -> tuple[Analysis, DashboardView]:
        chat = self.repository.get_analysis(chat_id, kind="dashboard")
        if chat is None:
            raise RunNotFoundError(f"Dashboard chat {chat_id} not found.")
        return chat, self.dashboards.view(chat.dashboard, chat.dashboard_day)

    def _answer(self, chat: Analysis, basis: DashboardView, history: list[AnalysisMessage], text: str,
                shown: str | None) -> AnalysisMessage:
        model = self.settings.llm_model
        offer = open_offer(history)
        template, _ = self.dashboards.find(basis.id)
        context = context_text(basis, template.description, shown, offer)
        llm, decision = self._ask(chat.id, model, lambda llm: decide(
            llm, context, [(m.role, m.content) for m in history], text))
        if isinstance(decision, AnalysisMessage):
            return decision  # the recorded error

        logger.info("Chat of dashboard %s, %s: %s", basis.id, chat.dashboard_day, decision.action)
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
        check = check_text(decision.reply, numbers_of(basis), [], cited=["dashboard"], ignore_text=text)
        kind = "answer" if decision.action == "answer" else "clarification"
        return self._record(chat.id, kind, decision.reply, llm, model,
                            details={"number_check": check.model_dump(exclude={"finding"})})

    # -- internals -------------------------------------------------------------------------

    def _chat(self, dashboard_id: str, day: dt.date) -> Analysis:
        self.dashboards.find(dashboard_id)
        chat = self.repository.get_dashboard_chat(dashboard_id, day)
        if chat is None:
            raise RunNotFoundError(f"Dashboard {dashboard_id} has no chat for {day.isoformat()}.")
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
    def _brief_from(text: str, view: DashboardView) -> str:
        """When the model forgot the brief: the user's own words, with the day they were looking at."""
        return f"{text} (asked about {view.title}, {view.numbers.day.isoformat()})"


# -- what the agent reads, and what its numbers are checked against --------------------------


def numbers_of(view: DashboardView) -> list[Metric]:
    """Every number on the dashboard, with the differences context_text() lists."""
    metrics = []

    def add(name: str, value: float | None, unit: str | None = None) -> None:
        if value is not None:
            metrics.append(Metric(name=name, value=value, unit=unit))

    for scope in view.numbers.scopes:
        for kpi in scope.kpis:
            name = f"{scope.label}: {kpi.label}"
            add(name, kpi.value, kpi.unit)
            add(f"{name}, usual", kpi.usual, kpi.unit)
            add(f"{name}, change", kpi.change_pct, "%")
            add(f"{name}, difference", _difference(kpi), kpi.unit)
        for part in scope.breakdowns:
            for item in part.items:
                name = f"{scope.label}: {part.title}, {item.item}"
                add(name, item.value, part.unit)
                add(f"{name}, usual", item.usual, part.unit)
                add(f"{name}, change", item.change_pct, "%")
        for point in scope.trend:
            add(f"{scope.label}: {view.numbers.trend_title}, {point.day}", point.value)
    return metrics


def context_text(view: DashboardView, data: str, chosen: str | None, offer: AnalysisMessage | None) -> str:
    """The dashboard as the agent reads it. chosen: the branch on screen; offer: what a "yes" would start."""
    numbers = view.numbers
    names = [s.label for s in numbers.scopes]
    on_screen = next((s.label for s in numbers.scopes if s.name == chosen), names[0])
    lines = [
        f"{view.title}, dataset {view.dataset_name}: {data}",
        f"Day shown: {numbers.weekday}, {numbers.day.isoformat()}. "
        f"Days with data: {view.first_day.isoformat()} to {view.latest_day.isoformat()}.",
        "Usual: the average of the same weekday in the weeks before "
        f"({', '.join(d.isoformat() for d in numbers.usual_days)}).",
        f"{view.scope_label} chosen on screen: {on_screen}.",
    ]
    if view.notice:
        lines.append(f"Notice on the page: {view.notice}")
    if numbers.missing:
        lines.append(f"No sales arrived from: {', '.join(numbers.missing)}. The change leaves them out on both sides.")
    if numbers.not_compared:
        lines.append(f"Too new to compare: {', '.join(numbers.not_compared)}. Not part of the change.")
    lines += [_scope_text(scope, numbers.trend_title) for scope in numbers.scopes]
    lines.append("## Checks\n" + "\n".join(f"- {c.name}: {c.status}. {c.detail}" for c in numbers.checks))
    lines.append("## Where the numbers come from (the SQL is on the page, under \"How this was updated\")\n"
                 + "\n".join(f"- {q.name}: {q.purpose}" for q in numbers.queries))
    if offer is not None:
        lines.append(f"## Open offer (start_analysis is possible)\n{offer.details.get('title') or 'New analysis'}: "
                     f"{offer.details['brief']}")
    else:
        lines.append("## Open offer\nNone: start_analysis is not possible.")
    return "\n".join(lines)


def _scope_text(scope: ScopeNumbers, trend_title: str) -> str:
    if not scope.has_data:
        return f"## {scope.label}\nNo sales were recorded on this day."
    lines = [f"## {scope.label}"]
    lines += [f"- {kpi.label}: {_amount(kpi.value, kpi.unit)}" + _compared(kpi.usual, kpi.change_pct, _difference(kpi))
              for kpi in scope.kpis]
    lines += [_breakdown_text(part) for part in scope.breakdowns if part.items]
    lines.append(f"{trend_title}: " + "; ".join(
        f"{p.day:%a} {p.day.isoformat()} {_amount(p.value)}" for p in scope.trend))
    return "\n".join(lines)


def _breakdown_text(part: Breakdown) -> str:
    unit = f" ({part.unit})" if part.unit else ""
    items = "; ".join(f"{i.item}: {_amount(i.value)}{_compared(i.usual, i.change_pct)}" for i in part.items)
    return f"{part.title}{unit}: {items}"


def _compared(usual: float | None, change: float | None, difference: float | None = None) -> str:
    if usual is None:
        return ""
    parts = [f"usual {_amount(usual)}"]
    if difference is not None:
        parts.append(f"difference {difference:+,.2f}")
    if change is not None:
        parts.append(f"change {change:+.1f}%")
    return f" ({', '.join(parts)})"


def _difference(kpi: KpiValue) -> float | None:
    """The day minus a usual day, only where the change compares exactly these two numbers.

    With a branch too new to compare the value holds more than the usual number does.
    """
    if kpi.value is None or not kpi.usual or kpi.change_pct is None:
        return None
    if abs((kpi.value / kpi.usual - 1) * 100 - kpi.change_pct) > 0.2:
        return None
    return round(kpi.value - kpi.usual, 2)


def _amount(value: float | None, unit: str | None = None) -> str:
    if value is None:
        return "no data"
    text = f"{value:,.2f}".removesuffix(".00")
    return f"{text} {unit}" if unit else text
