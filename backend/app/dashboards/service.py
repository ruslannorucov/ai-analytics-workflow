"""DashboardService: dashboards that people build from the results of their analyses.

    create("Branch sales")                   an empty dashboard, or one with its first card
    add_card(id, run_id, chart=spec)         a chart of a finished run
    add_card(id, run_id, metric="q1_total")  a key number of a finished run
    view(id)                                 the cards, placed by layout.py
    results(id)                              the charts and numbers "Add chart" offers
    edit(id, title=..., cards=[...])         a save of the Edit mode: everything, or nothing
    save_filters(id, filters, cards)         the filters everybody sees (looking through others: filtering.py)
    period_of(run_id, chart=spec)            the days a result covers, and whether they can move

A card is a copy: the chart or number, the SQL that ran and the rows it draws are read from
the recorded results of the run (app.run_steps) and stored with the card. So a dashboard
opens without a query and without an AI call, and a later edit of the report, or deleting
the analysis, does not change it. Code checks that a chart can be drawn from the stored
rows: the browser says which result to add, never what its numbers are. An edit on the
dashboard is kept beside the copy (CardEdit) and goes through the same check. So are the
newer numbers of the daily refresh (refresh.py); cards.py puts the three together.

Every card names its own data source, so one dashboard can mix several.
"""

import datetime as dt
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.datasets import DatasetCatalog
from app.history import DashboardCard, DashboardNotFoundError, FinishedRun, Run, RunNotFoundError, RunRepository
from app.models.agent_outputs import ChartSpec, Metric, QueryOutput, SqlAnalysisResult
from app.models.enums import RunStatus
from app.reports import ReportContent, ReportNotAvailableError, build_report_content, check_chart

from .cards import FRESH_FOR, Card, Rolling, describe_period, read_cards, read_rolling
from .layout import Wish, arrange
from .models import (
    AvailableResults,
    CardChange,
    CardContent,
    CardEdit,
    CardPeriod,
    CardSize,
    ChartResult,
    DashboardCardView,
    DashboardSummary,
    DashboardView,
    Filters,
    NumberResult,
    PeriodMode,
    RunResults,
)
from .plan import read_plan

logger = logging.getLogger(__name__)

MAX_CARDS = 24  # a page people can still read; every chart card brings up to 400 rows
MAX_RESULT_RUNS = 200  # "Add chart" lists the newest calculations; older ones are added from their analysis
_QUERY_NUMBER = re.compile(r"^q(\d+)_")  # q1_late_rate_latest was computed from the first query


class CardNotPossibleError(ValueError):
    """The result cannot be put on a dashboard; the message says why."""


@dataclass(frozen=True)
class FinishedResult:
    """What a finished run offers. The second of each pair: it is on the dashboard already."""

    record: FinishedRun
    report: ReportContent  # its queries come without rows
    charts: list[tuple[ChartSpec, bool]]
    numbers: list[tuple[Metric, bool]]


class DashboardService:
    def __init__(self, repository: RunRepository, datasets: DatasetCatalog):
        self._repository = repository
        self._datasets = datasets

    # Unknown ids: DashboardNotFoundError, RunNotFoundError. A run without a report:
    # ReportNotAvailableError. A chart that cannot be drawn: ReportEditError.

    def summaries(self) -> list[DashboardSummary]:
        """The dashboards, the last changed first."""
        return [DashboardSummary.model_validate(d, from_attributes=True) for d in self._repository.list_dashboards()]

    def view(self, dashboard_id: UUID) -> DashboardView:
        return self.page(dashboard_id, self.cards(dashboard_id))

    def page(self, dashboard_id: UUID, cards: list[Card]) -> DashboardView:
        """The page with these cards, which are those of the dashboard, maybe filtered (filtering.py)."""
        dashboard = self._repository.get_dashboard(dashboard_id)
        names = {dataset: self._datasets.name_of(dataset) for dataset in {card.row.dataset for card in cards}}
        now = dt.datetime.now(dt.UTC)
        asked, plan = dashboard.insights_at, read_plan(dashboard.plan, self._repository)
        building = plan is not None and plan.status == "building"  # one call for all of its cards, at the end
        return DashboardView(
            id=dashboard.id, title=dashboard.title, created_at=dashboard.created_at, updated_at=dashboard.updated_at,
            refreshed_at=max((card.result.tried_at for card in cards if card.result), default=None),
            refresh_due=any(card.refresh_due(now) for card in cards),
            filters=dashboard.filters or {},
            plan=plan,
            insights_due=not building and (asked is None or now - asked >= FRESH_FOR) and any(card.insight_due for card in cards),
            cards=[_show(cards[i], size, names[cards[i].row.dataset])
                   for i, size in arrange([card.shown for card in cards], [card.wish for card in cards])],
        )

    def create(self, title: str, run_id: UUID | None = None, *, chart: ChartSpec | None = None,
               metric: str | None = None, period: PeriodMode | None = None) -> DashboardView:
        """A new dashboard. With a run: together with its first card, or not at all."""
        with self._repository.together():
            dashboard = self._repository.create_dashboard(title)
            if run_id is not None:
                self.add_card(dashboard.id, run_id, chart=chart, metric=metric, period=period)
        logger.info("Dashboard %s created", dashboard.id)
        return self.view(dashboard.id)

    def edit(self, dashboard_id: UUID, *, title: str | None = None, cards: Sequence[CardChange] = (),
             remove: Sequence[UUID] = ()) -> DashboardView:
        """Another name, changed cards and removed cards, all of them or none.

        Raises CardNotPossibleError and ReportEditError when a card cannot be changed like this.
        """
        with self._repository.together():
            if title is not None:
                self._repository.rename_dashboard(dashboard_id, title)
            stored = {card.id: card for card in self.cards(dashboard_id)} if cards else {}
            for change in cards:
                card = stored.get(change.id)
                if card is None:
                    raise DashboardNotFoundError("A card you changed is not on this dashboard any more.")
                self._repository.edit_dashboard_card(
                    dashboard_id, card.id, _stored(_changed(card, change)))
            for card_id in remove:
                self._repository.remove_dashboard_card(dashboard_id, card_id)
        logger.info("Dashboard %s edited: %d cards changed, %d removed", dashboard_id, len(cards), len(remove))
        return self.view(dashboard_id)

    def results(self, dashboard_id: UUID, analysis_id: UUID | None = None) -> AvailableResults:
        """What "Add chart" offers: the charts and key numbers of finished runs, as their reports show them.

        Of all data sources, the last finished first. analysis_id: only of this analysis.
        """
        names: dict[str, str] = {}
        items = []
        finished, more = self.finished_results(dashboard_id, analysis_id)
        for result in finished:
            run = result.record.run
            if run.dataset not in names:
                names[run.dataset] = self._datasets.name_of(run.dataset)
            items.append(RunResults(
                run_id=run.id, analysis_id=run.analysis_id, analysis_title=result.record.analysis_title,
                question=run.question if run.trigger == "chat" else None, dataset=run.dataset,
                dataset_name=names[run.dataset], data_at=run.finished_at,
                charts=[ChartResult(chart=chart, added=added) for chart, added in result.charts],
                numbers=[NumberResult(metric=metric, added=added) for metric, added in result.numbers],
            ))
        return AvailableResults(items=items, more=more)

    def finished_results(self, dashboard_id: UUID, analysis_id: UUID | None = None) -> tuple[list[FinishedResult], bool]:
        """The newest finished runs with their charts and key numbers, and whether there are older ones."""
        self._repository.get_dashboard(dashboard_id)
        contents = [(card.run_id, CardContent.model_validate(card.content))
                    for card in self._repository.list_dashboard_cards(dashboard_id)]
        charts = [(run_id, content.chart) for run_id, content in contents if content.chart]
        numbers = {(run_id, content.metric.name) for run_id, content in contents if content.metric}
        finished = self._repository.list_finished_runs(MAX_RESULT_RUNS + 1, analysis_id)
        results = []
        for record in finished[:MAX_RESULT_RUNS]:
            run = record.run
            try:
                report = build_report_content(run, record.steps, edit=record.edit)
            except ReportNotAvailableError:
                continue
            offered = FinishedResult(record, report, [(c, (run.id, c) in charts) for c in report.charts],
                                     [(m, (run.id, m.name) in numbers) for m in report.key_metrics])
            if offered.charts or offered.numbers:
                results.append(offered)
        return results, len(finished) > MAX_RESULT_RUNS

    def report_of(self, run: Run) -> ReportContent:
        """The report of one run as people see it, with the rows. Raises ReportNotAvailableError."""
        return build_report_content(run, self._repository.list_steps(run.id), edit=self._repository.latest_report_edit(run.id))

    def hide(self, dashboard_id: UUID) -> None:
        self._repository.hide_dashboard(dashboard_id)

    def add_card(self, dashboard_id: UUID, run_id: UUID, *, chart: ChartSpec | None = None,
                 metric: str | None = None, period: PeriodMode | None = None, wish: Wish = Wish(),
                 chart_title: str | None = None, brief: str = "") -> DashboardCard:
        """Copy a chart, or a key number by its name, from a finished run.

        period: a person's choice to keep it up to date or as it is; None: code decides.
        wish, chart_title, brief: what the Dashboard Agent chose for it: its place, another title, and
        what its insight should look at.
        Raises also CardNotPossibleError and DashboardCardExistsError.
        """
        run, content, rolling = self._result(run_id, chart, metric)
        if period == "rolling" and rolling.why_not:
            raise CardNotPossibleError(f"This cannot be kept up to date. {rolling.why_not}")
        edit = CardEdit(period=period if period != rolling.default else None, brief=brief)
        if content.chart and chart_title and chart_title != content.chart.title:
            edit = edit.model_copy(update={"chart": content.chart.model_copy(update={"title": chart_title})})
        card = self._repository.add_dashboard_card(
            dashboard_id, run, "chart" if chart else "number", content.model_dump(mode="json"), max_cards=MAX_CARDS,
            edit=_stored(edit), place=wish.place, width=wish.width if chart else None)
        logger.info("Dashboard %s: %s card added from run %s (dataset %s)", dashboard_id, card.kind, run_id, run.dataset)
        return card

    def period_of(self, run_id: UUID, *, chart: ChartSpec | None = None, metric: str | None = None) -> CardPeriod:
        """What add_card() would do with the period of this result. Raises what add_card() raises."""
        run, content, rolling = self._result(run_id, chart, metric)
        return describe_period(rolling, "fixed" if rolling.why_not else rolling.default, rolling.data_end)

    def remove_card(self, dashboard_id: UUID, card_id: UUID) -> None:
        self._repository.remove_dashboard_card(dashboard_id, card_id)

    def save_filters(self, dashboard_id: UUID, filters: Filters, cards: Mapping[UUID, Filters]) -> None:
        """Keep these filters for everybody; a card that is left out has none of its own.

        The numbers follow with DashboardRefresher.refresh(new_filters=True).
        """
        with self._repository.together():
            self._repository.set_dashboard_filters(dashboard_id, (
                filters.model_dump(mode="json") if filters or filters.slicer else None))
            for card in self.cards(dashboard_id):
                own = cards.get(card.id, Filters())
                if own != card.edit.filters:
                    self._repository.edit_dashboard_card(
                        dashboard_id, card.id, _stored(card.edit.model_copy(update={"filters": own})))
        logger.info("Dashboard %s: filters saved", dashboard_id)

    def cards(self, dashboard_id: UUID) -> list[Card]:
        """In the order of adding."""
        dashboard = self._repository.get_dashboard(dashboard_id)
        return read_cards(self._repository.list_dashboard_cards(dashboard_id), self._repository, self._datasets,
                          dashboard.filters)

    def _result(self, run_id: UUID, chart: ChartSpec | None, metric: str | None) -> tuple[Run, CardContent, Rolling]:
        """The named result of a finished run, checked, and whether it can be kept up to date."""
        run = self._repository.get_run(run_id)
        if run is None:
            raise RunNotFoundError(f"Run {run_id} not found.")
        report = build_report_content(run, self._repository.list_steps(run_id))
        if run.status not in (RunStatus.COMPLETED, RunStatus.NEEDS_REVIEW) or report.analysis is None:
            raise CardNotPossibleError("Only the results of a finished analysis can be added.")
        content = _chart_content(chart, report.analysis) if chart else _number_content(metric or "", report.analysis)
        origin = self._repository.origins_of_runs([run_id]).get(run_id)
        return run, content, read_rolling(content, run.dataset, origin, self._datasets)


def _stored(edit: CardEdit) -> dict[str, Any] | None:
    """An edit for the database; None when nothing is different from the card as it was added."""
    return edit.model_dump(mode="json") if edit != CardEdit() else None


def _changed(card: Card, change: CardChange) -> CardEdit:
    """The edit of a card after a change, checked. A card that looks as it was added again has none."""
    content, edit = card.content, card.edit
    if (change.chart is not None and content.chart is None) or (change.title is not None and content.metric is None):
        raise CardNotPossibleError("A chart card takes a chart, a number card a title.")
    if change.chart is not None:
        # Filters can leave too few rows to check a chart by; the result as it was added has them all.
        rows = card.content.query if card.outcome.applied else card.now.query
        chart = check_chart(change.chart, [rows], f'"{change.chart.title}"')
        # A title or explanation that was not touched is the one the page showed, maybe one of
        # the insights: it does not become the person's own.
        before, shown = edit.chart or content.chart, card.shown.chart
        chart = chart.model_copy(update={
            name: getattr(before, name) for name in ("title", "caption") if getattr(chart, name) == getattr(shown, name)})
        edit = edit.model_copy(update={"chart": chart if chart != content.chart else None})
    if change.title is not None:
        title = " ".join(change.title.split())
        if not title:
            raise CardNotPossibleError("The name of a number is empty.")
        edit = edit.model_copy(update={"title": title if title != card.now.metric.description else None})
    if change.brief is not None:
        edit = edit.model_copy(update={"brief": change.brief.strip()})
    if change.period is not None:
        if change.period == "rolling" and card.rolling.why_not:
            raise CardNotPossibleError(f"This card cannot be kept up to date. {card.rolling.why_not}")
        edit = edit.model_copy(update={"period": change.period if change.period != card.rolling.default else None})
    return edit


def _show(card: Card, size: CardSize, dataset_name: str) -> DashboardCardView:
    row, shown = card.row, card.shown
    return DashboardCardView(
        id=card.id, kind=row.kind, size=size, chart=shown.chart, metric=shown.metric, query=shown.query,
        brief=card.edit.brief, insight=card.insight_text, period=card.period(),
        refresh_error=card.result.error if card.result and (card.kept_current or card.filters_changed) else None,
        filters=card.edit.filters, filtered=card.outcome, empty=card.empty,
        dataset=row.dataset, dataset_name=dataset_name, data_at=card.data_at,
        analysis_id=row.analysis_id, analysis_title=row.analysis_title, run_id=row.run_id,
    )


def _chart_content(chart: ChartSpec, analysis: SqlAnalysisResult) -> CardContent:
    checked = check_chart(chart, analysis.queries, f'"{chart.title}"')
    return CardContent(chart=checked, query=next(q for q in analysis.queries if q.purpose == checked.query))


def _number_content(name: str, analysis: SqlAnalysisResult) -> CardContent:
    metric = next((m for m in analysis.metrics if m.name == name), None)
    if metric is None:
        raise CardNotPossibleError(f'This analysis has no number "{name}".')
    return CardContent(metric=metric, query=query_of(metric, analysis.queries))


def query_of(metric: Metric, queries: list[QueryOutput]) -> QueryOutput | None:
    """The query a number was computed from, without its rows: a tile draws none."""
    number = _QUERY_NUMBER.match(metric.name)
    index = int(number.group(1)) - 1 if number else -1
    if not 0 <= index < len(queries):
        return None
    return queries[index].model_copy(update={"sample_rows": [], "chart_rows": []})
