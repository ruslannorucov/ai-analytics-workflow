"""DashboardService: dashboards that people build from the results of their analyses.

    create("Branch sales")                   an empty dashboard, or one with its first card
    add_card(id, run_id, chart=spec)         a chart of a finished run
    add_card(id, run_id, metric="q1_total")  a key number of a finished run
    view(id)                                 the cards, placed by layout.py

A card is a copy: the chart or number, the SQL that ran and the rows it draws are read from
the recorded results of the run (app.run_steps) and stored with the card. So a dashboard
opens without a query and without an AI call, and a later edit of the report, or deleting
the analysis, does not change it. Code checks that a chart can be drawn from the stored
rows: the browser says which result to add, never what its numbers are.

Every card names its own data source, so one dashboard can mix several.
"""

import logging
import re
from uuid import UUID

from app.datasets import DatasetCatalog
from app.history import DashboardCard, RunNotFoundError, RunRepository
from app.models.agent_outputs import ChartSpec, Metric, QueryOutput, SqlAnalysisResult
from app.models.enums import RunStatus
from app.reports import build_report_content, check_edit

from .layout import arrange
from .models import CardContent, CardSize, DashboardCardView, DashboardSummary, DashboardView

logger = logging.getLogger(__name__)

MAX_CARDS = 24  # a page people can still read; every chart card brings up to 400 rows
_QUERY_NUMBER = re.compile(r"^q(\d+)_")  # q1_late_rate_latest was computed from the first query


class CardNotPossibleError(ValueError):
    """The result cannot be put on a dashboard; the message says why."""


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
        dashboard = self._repository.get_dashboard(dashboard_id)
        cards = self._repository.list_dashboard_cards(dashboard_id)
        contents = [CardContent.model_validate(card.content) for card in cards]
        names = {dataset: self._datasets.name_of(dataset) for dataset in {card.dataset for card in cards}}
        return DashboardView(
            id=dashboard.id, title=dashboard.title, created_at=dashboard.created_at, updated_at=dashboard.updated_at,
            cards=[_show(cards[i], contents[i], size, names[cards[i].dataset]) for i, size in arrange(contents)],
        )

    def create(self, title: str, run_id: UUID | None = None, *, chart: ChartSpec | None = None,
               metric: str | None = None) -> DashboardView:
        """A new dashboard. With a run: together with its first card, or not at all."""
        with self._repository.together():
            dashboard = self._repository.create_dashboard(title)
            if run_id is not None:
                self.add_card(dashboard.id, run_id, chart=chart, metric=metric)
        logger.info("Dashboard %s created", dashboard.id)
        return self.view(dashboard.id)

    def rename(self, dashboard_id: UUID, title: str) -> DashboardView:
        self._repository.rename_dashboard(dashboard_id, title)
        return self.view(dashboard_id)

    def hide(self, dashboard_id: UUID) -> None:
        self._repository.hide_dashboard(dashboard_id)

    def add_card(self, dashboard_id: UUID, run_id: UUID, *, chart: ChartSpec | None = None,
                 metric: str | None = None) -> DashboardCard:
        """Copy a chart, or a key number by its name, from a finished run.

        Raises also CardNotPossibleError and DashboardCardExistsError.
        """
        run = self._repository.get_run(run_id)
        if run is None:
            raise RunNotFoundError(f"Run {run_id} not found.")
        report = build_report_content(run, self._repository.list_steps(run_id))
        if run.status not in (RunStatus.COMPLETED, RunStatus.NEEDS_REVIEW) or report.analysis is None:
            raise CardNotPossibleError("Only the results of a finished analysis can be added.")
        content = _chart_content(chart, report.analysis) if chart else _number_content(metric or "", report.analysis)
        card = self._repository.add_dashboard_card(
            dashboard_id, run, "chart" if chart else "number", content.model_dump(mode="json"), max_cards=MAX_CARDS)
        logger.info("Dashboard %s: %s card added from run %s (dataset %s)", dashboard_id, card.kind, run_id, run.dataset)
        return card

    def remove_card(self, dashboard_id: UUID, card_id: UUID) -> None:
        self._repository.remove_dashboard_card(dashboard_id, card_id)


def _show(card: DashboardCard, content: CardContent, size: CardSize, dataset_name: str) -> DashboardCardView:
    return DashboardCardView(
        id=card.id, kind=card.kind, size=size, chart=content.chart, metric=content.metric, query=content.query,
        dataset=card.dataset, dataset_name=dataset_name, data_at=card.data_at,
        analysis_id=card.analysis_id, analysis_title=card.analysis_title, run_id=card.run_id,
    )


def _chart_content(chart: ChartSpec, analysis: SqlAnalysisResult) -> CardContent:
    [checked] = check_edit([chart], analysis.queries)
    return CardContent(chart=checked, query=next(q for q in analysis.queries if q.purpose == checked.query))


def _number_content(name: str, analysis: SqlAnalysisResult) -> CardContent:
    metric = next((m for m in analysis.metrics if m.name == name), None)
    if metric is None:
        raise CardNotPossibleError(f'This analysis has no number "{name}".')
    return CardContent(metric=metric, query=_query_of(metric, analysis.queries))


def _query_of(metric: Metric, queries: list[QueryOutput]) -> QueryOutput | None:
    """The query a number was computed from, without its rows: a tile draws none."""
    number = _QUERY_NUMBER.match(metric.name)
    index = int(number.group(1)) - 1 if number else -1
    if not 0 <= index < len(queries):
        return None
    return queries[index].model_copy(update={"sample_rows": [], "chart_rows": []})
