"""DashboardFilters: a dashboard seen through filters that are not stored. SQL only, no AI.

    options(id)          what it can be filtered by: fields with their values, which cards each of
                         them fits, and what a click on a chart means
    view(id, active)     the page with the filters that are set now

Three levels, put together for each card (CardFilters.merge):

    the whole dashboard     date, branch, channel ...
    a click on a chart      replaces the dashboard's filter of that field, for all other cards
    the card itself         what it sets itself wins on this card

A card whose numbers are already those of its filters (the saved ones, or none) is shown as it is
stored, without a query. The others run their approved SQL with the filters in it (calculate.py).
Results are kept for some minutes: going back to an earlier choice costs no query.
"""

import datetime as dt
import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import UUID

from app.datasets import DatasetCatalog
from app.public_errors import internal_error
from app.teams.scope import in_this_scope

from .calculate import CannotCalculateError, Sources, apply_filters, calculate
from .cards import Card
from .fields import MAX_VALUES, SourceField, SourceFields, unit_of
from .filter_sql import trace_output
from .models import (
    ActiveFilters,
    CardFilters,
    CardResult,
    ChartClick,
    ClickTarget,
    DashboardView,
    DateFilter,
    FieldFilter,
    FilterField,
    FilterOptions,
    FilterOutcome,
    Filters,
    SkippedFilter,
)
from .service import DashboardService

logger = logging.getLogger(__name__)

QUERIES_AT_ONCE = 3  # for all pages together: filters must not take the connections of the analyses
KEEP_SECONDS = 300.0
_ANY_DAYS = DateFilter(start="2000-01-01", end="2000-01-02")  # to find out whether a date filter fits
_DATE = "date"


class DashboardFilters:
    """One object for the whole server: it holds the threads and the kept results."""

    def __init__(self, dashboards: DashboardService, datasets: DatasetCatalog):
        self._dashboards = dashboards
        self._datasets = datasets
        self._sources = Sources(datasets, keep_seconds=KEEP_SECONDS)
        self._threads = ThreadPoolExecutor(QUERIES_AT_ONCE, thread_name_prefix="filters")

    # Unknown dashboards: DashboardNotFoundError.

    def options(self, dashboard_id: UUID) -> FilterOptions:
        cards = [card for card in self._dashboards.cards(dashboard_id) if card.rolling.can_query]
        sources: dict[str, SourceFields] = {}
        for dataset in dict.fromkeys(card.row.dataset for card in cards):
            try:
                sources[dataset] = self._sources.fields(dataset)
            except CannotCalculateError as exc:  # its cards stay as they are; the others can be filtered
                logger.warning("No filters for data source %s: %s", dataset, exc)
        cards = [card for card in cards if card.row.dataset in sources]
        fits = {name: [] for source in sources.values() for name in source.fields}
        dated, clicks = [], {}
        for card in cards:
            source = sources[card.row.dataset]
            every = CardFilters(date=_ANY_DAYS, own_date=True)
            if self._apply(card, every, source).start:
                dated.append(card.id)
            for name in source.fields:
                if self._apply(card, CardFilters(fields=(FieldFilter(field=name, values=("x",)),)), source).fields:
                    fits[name].append(card.id)
            if target := self._target(card, source):
                clicks[card.id] = target[0]
        fields = [self._field(name, ids, sources) for name, ids in fits.items() if ids]
        days = self._days({card.row.dataset for card in cards if card.id in dated})
        return FilterOptions(fields=[field for field in fields if field.values], date_cards=dated, clicks=clicks,
                             first_day=min((first for first, _ in days), default=None),
                             last_day=max((last for _, last in days), default=None))

    def view(self, dashboard_id: UUID, active: ActiveFilters) -> DashboardView:
        cards = self._dashboards.cards(dashboard_id)
        clicked = self._click(cards, active.click)
        shown = self._threads.map(in_this_scope(lambda card: self._filtered(card, active, clicked)), cards)
        view = self._dashboards.page(dashboard_id, list(shown))
        # Whether the stored numbers are due is a question about the page without these filters.
        return view.model_copy(update={"refresh_due": False, "insights_due": False})

    def forget(self) -> None:
        """New data is there: do not show results from before."""
        self._sources.forget()

    def close(self) -> None:
        self._threads.shutdown(wait=False, cancel_futures=True)

    # -- one card --------------------------------------------------------------------------------------

    def _filtered(self, card: Card, active: ActiveFilters, clicked: Filters) -> Card:
        dashboard = active.filters
        if active.click and card.id != active.click.card_id:
            dashboard = Filters(date=clicked.date or dashboard.date, fields=tuple(
                {f.field: f for f in (*dashboard.fields, *clicked.fields)}.values()))
        own = active.cards.get(card.id, Filters())
        wanted = CardFilters.merge(dashboard, own)
        # The page shows the filters that are set now, so the card has to name them too.
        card = replace(card, edit=card.edit.model_copy(update={"filters": own}), wanted=wanted)
        stored = card.result.filters if card.result and card.result.query else CardFilters()
        if stored == wanted:
            return card
        if not wanted and not card.outcome.applied:
            return _with_outcome(card, wanted, FilterOutcome())
        try:
            if not card.rolling.can_query:
                raise CannotCalculateError(card.rolling.why_not or "Its query is not known.")
            if not card.outcome.applied:  # does anything fit? If not, the stored numbers are the right ones
                outcome = self._apply(card, wanted, self._sources.fields(card.row.dataset))
                if not outcome.applied:
                    return _with_outcome(card, wanted, outcome)
            return replace(card, result=calculate(card, wanted, self._sources))
        except CannotCalculateError as exc:
            why = str(exc)
        except Exception as exc:
            why = internal_error(logger, "The filter failed because of an internal error", exc,
                                 log_message=f"Filtering card {card.id} failed")
        skipped = [SkippedFilter(filter=name, label=name.replace("_", " ").capitalize(), why=why)
                   for name in ([_DATE] if wanted.date else []) + [f.field for f in wanted.fields]]
        return _with_outcome(card, wanted, card.outcome.model_copy(update={"skipped": skipped}))

    def _apply(self, card: Card, filters: CardFilters, source: SourceFields) -> FilterOutcome:
        """What these filters would do; no query runs, except for the newest day of the data."""
        dataset = card.row.dataset
        days = None
        if filters.date is not None and filters.date.is_relative:
            days = self._sources.days(dataset)
        dialect = self._datasets.data_source(dataset).sql_dialect
        return apply_filters(card.content.query.sql, dialect, card, filters, source, days)[1]

    # -- clicks ------------------------------------------------------------------------------------------

    def _target(self, card: Card, source: SourceFields) -> tuple[ClickTarget, SourceField | None, str] | None:
        """What the bars or points of a chart stand for: (target, its field, the unit of a date)."""
        chart = card.shown.chart
        if chart is None:
            return None
        dialect = self._datasets.data_source(card.row.dataset).sql_dialect
        origin = trace_output(card.content.query.sql, dialect, source.views, chart.x)
        if origin is None:
            return None
        if date := source.views[origin.view].date_column(origin.column):
            unit = origin.unit if origin.unit != "day" else date[1]
            return ClickTarget(filter=_DATE, label="Date"), None, unit
        field = source.by_column(origin.view, origin.column)
        return (ClickTarget(filter=field.name, label=field.label), field, "") if field else None

    def _click(self, cards: Iterable[Card], click: ChartClick | None) -> Filters:
        """The filter a click stands for; an empty one when the chart is gone or means nothing."""
        card = next((card for card in cards if click and card.id == click.card_id), None)
        if card is None or not card.rolling.can_query:
            return Filters()
        try:
            target = self._target(card, self._sources.fields(card.row.dataset))
        except CannotCalculateError:
            return Filters()
        if target is None:
            return Filters()
        _, field, unit = target
        if field is not None:
            return Filters(fields=(FieldFilter(field=field.name, values=(click.value,)),))
        days = unit_of(click.value, unit)
        return Filters(date=DateFilter(start=days[0], end=days[1])) if days else Filters()

    def _days(self, datasets: Iterable[str]) -> list[tuple[dt.date, dt.date]]:
        """The first and the last day of each data source that says it."""
        found = []
        for dataset in datasets:
            try:
                days = self._sources.days(dataset)
            except CannotCalculateError as exc:
                logger.warning("No days for data source %s: %s", dataset, exc)
                continue
            if days:
                found.append(days)
        return found

    # -- the values of a field -----------------------------------------------------------------------------

    def _field(self, name: str, cards: list[UUID], sources: dict[str, SourceFields]) -> FilterField:
        """A field with the values of every data source that has it."""
        values, names, label = {}, [], name
        for dataset, source in sources.items():
            field = source.fields.get(name)
            if field is None:
                continue
            template = self._datasets.get(dataset)
            names.append(template.name)
            label = field.label
            listed = field.values
            if not listed:
                try:
                    listed = [str(row[0]) for row in self._sources.run(dataset, field.values_sql(template.schema_name)).rows]
                except CannotCalculateError as exc:
                    logger.warning("No values for %s of data source %s: %s", name, dataset, exc)
            values.update(dict.fromkeys(value for value in listed if value and len(value) <= 200))
        return FilterField(name=name, label=label, values=list(values)[:MAX_VALUES], more=len(values) > MAX_VALUES,
                           sources=names, cards=cards)


def _with_outcome(card: Card, wanted: CardFilters, outcome: FilterOutcome) -> Card:
    """The card with its stored numbers, and what is to be said about the filters."""
    result = card.result if card.result and card.result.query else CardResult(
        query=card.now.query, metric=card.now.metric, at=card.data_at, data_end=card.data_end, tried_at=card.data_at)
    return replace(card, result=result.model_copy(update={"filters": wanted, "outcome": outcome}))
