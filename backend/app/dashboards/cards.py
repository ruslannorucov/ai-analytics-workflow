"""A stored card, put together: what was added, what the refresh found, what a person changed.

    content   the result as it was added            (app.dashboard_cards.content)
    result    the newest numbers, from the refresh  (.result)     laid over the content
    edit      what a person changed                 (.edit)       laid over both
    insight   what the LLM wrote about the numbers  (.insight)    shown while it is about these numbers

This module also decides whether the card is kept up to date. A person's choice wins; without one
a card rolls when its period ended with the newest data of its time ("the last 3 months"), and
stays as it is when it is about a past period ("why did sales fall in October?").
"""

import datetime as dt
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from app.datasets import DatasetCatalog, UnknownDatasetError, coverage_end
from app.history import DashboardCard, RunOrigin, RunRepository

from .models import CardContent, CardEdit, CardInsight, CardPeriod, CardResult, NextPeriod, PeriodMode
from .period import Move, SqlPeriod, moved_span, names_a_period, plan_move, read_period

FRESH_FOR = dt.timedelta(hours=12)  # a card refreshed less than this ago is not refreshed again by itself
RETRY_AFTER = dt.timedelta(hours=1)  # after a failure
LONGEST_UNIT = 367  # days until the next move of any period


@dataclass(frozen=True)
class Rolling:
    """Whether and how the dates of a query can move."""

    period: SqlPeriod = SqlPeriod()
    move: Move | None = None  # None: there are no dates to move; the same SQL reads the newest data
    data_end: dt.date | None = None  # the newest day of the data when the analysis ran
    why_not: str | None = None
    default: PeriodMode = "fixed"


@dataclass(frozen=True)
class Card:
    row: DashboardCard
    content: CardContent
    edit: CardEdit
    result: CardResult | None
    insight: CardInsight | None
    rolling: Rolling

    @property
    def id(self) -> UUID:
        return self.row.id

    @property
    def mode(self) -> PeriodMode:
        if self.rolling.why_not:
            return "fixed"
        return self.edit.period or self.rolling.default

    @property
    def now(self) -> CardContent:
        """The newest numbers, before a person's changes."""
        if self.result is None or self.result.query is None:
            return self.content
        return self.content.model_copy(update={"query": self.result.query, "metric": self.result.metric})

    @property
    def shown(self) -> CardContent:
        """The card as the page shows it."""
        shown = self.edit.apply(self.now)
        if shown.chart is None:
            return shown
        title, caption = shown.chart.title, shown.chart.caption
        if self.insight and self.insight.title and title == self.content.chart.title:
            title = self.insight.title
        # The explanation of the analysis describes its own numbers; a person's own stays.
        if (self.numbers_changed or self.insight_text) and caption == self.content.chart.caption:
            caption = ""
        return shown.model_copy(update={"chart": shown.chart.model_copy(update={"title": title, "caption": caption})})

    @property
    def data_at(self) -> dt.datetime:
        return (self.result and self.result.at) or self.row.data_at

    @property
    def data_end(self) -> dt.date | None:
        """The newest day of the data behind the numbers shown."""
        return self.result.data_end if self.result and self.result.query else self.rolling.data_end

    @property
    def basis(self) -> str:
        return _fingerprint(self.now)

    @property
    def numbers_changed(self) -> bool:
        """They are not the numbers the analysis found."""
        return self.basis != _fingerprint(self.content)

    @property
    def insight_text(self) -> str | None:
        return self.insight.text if self.insight and self.insight.basis == self.basis else None

    @property
    def insight_due(self) -> bool:
        """There is something new to write: other numbers, or another brief.

        A card with the numbers of its analysis needs none: the analysis explained them.
        """
        if not self.edit.brief and not self.numbers_changed:
            return False
        return self.insight is None or (self.insight.basis, self.insight.brief) != (self.basis, self.edit.brief)

    def refresh_due(self, now: dt.datetime) -> bool:
        if self.mode != "rolling":
            return False
        if self.result is None:
            return True
        return now - self.result.tried_at >= (RETRY_AFTER if self.result.error else FRESH_FOR)

    def period(self) -> CardPeriod:
        return describe_period(self.rolling, self.mode, self.data_end)


def read_cards(rows: Iterable[DashboardCard], repository: RunRepository, catalog: DatasetCatalog) -> list[Card]:
    rows = list(rows)
    origins = repository.origins_of_runs({row.run_id for row in rows}) if rows else {}
    cards = []
    for row in rows:
        content = CardContent.model_validate(row.content)
        cards.append(Card(
            row=row, content=content, edit=CardEdit.model_validate(row.edit or {}),
            result=CardResult.model_validate(row.result) if row.result else None,
            insight=CardInsight.model_validate(row.insight) if row.insight else None,
            rolling=read_rolling(content, row.dataset, origins.get(row.run_id), catalog),
        ))
    return cards


def read_rolling(content: CardContent, dataset: str, origin: RunOrigin | None, catalog: DatasetCatalog) -> Rolling:
    """Whether the result can be kept up to date, and whether it should be when nobody says otherwise."""
    try:
        template = catalog.get(dataset)
    except UnknownDatasetError:
        return Rolling(why_not="Its data source was removed.")
    data_end = coverage_end(origin.coverage) if origin and origin.coverage else None
    if template.kind == "file":
        return Rolling(data_end=data_end, why_not="It comes from an uploaded file, which does not change.")
    if content.query is None:
        return Rolling(data_end=data_end, why_not="The query behind this number is not known.")
    period = read_period(content.query.sql, catalog.data_source(dataset).sql_dialect)
    if period.fixed_because:
        return Rolling(period, data_end=data_end, why_not=period.fixed_because)
    if not period.dates:
        return Rolling(period, data_end=data_end, default="rolling")
    if template.coverage is None:
        return Rolling(period, data_end=data_end, why_not="Its data source does not say how new its data is.")
    if data_end is None:
        # The run did not record how new its data was. A person can still say that the period
        # ended with the newest data; code does not guess it.
        if period.end is None:
            return Rolling(period, why_not="It is not known how new the data of this analysis was.")
        return Rolling(period, plan_move(period, period.end), period.end)
    move = plan_move(period, data_end)
    # "October", asked in November, looks like "the last full month": the words of the question decide.
    past = period.end is not None and period.end < data_end and names_a_period(origin.question)
    return Rolling(period, move, data_end, default="rolling" if move.reaches_data and not past else "fixed")


def describe_period(rolling: Rolling, mode: PeriodMode, data_end: dt.date | None) -> CardPeriod:
    """data_end: the newest day of the data behind the numbers that are shown."""
    period, move = rolling.period, rolling.move
    if move is None or data_end is None:
        end = min(filter(None, [period.end, data_end]), default=None)
        return CardPeriod(mode=mode, can_roll=rolling.why_not is None, why=rolling.why_not, start=period.start, end=end)
    start, end = moved_span(period, move, data_end)
    after = None
    for days in range(1, LONGEST_UNIT):
        day = data_end + dt.timedelta(days=days)
        span = moved_span(period, move, day)
        if span != (start, end):
            after = NextPeriod(data_end=day, start=span[0], end=span[1])
            break
    return CardPeriod(mode=mode, can_roll=True, start=start, end=end, next=after)


def _fingerprint(content: CardContent) -> str:
    rows = content.query.rows_for_charts if content.chart and content.query else None
    value = content.metric.value if content.metric else None
    return hashlib.sha256(json.dumps([rows, value], sort_keys=True).encode()).hexdigest()[:32]
