"""Dashboards as people build them: a named list of cards, each a result of one of their analyses."""

import datetime as dt
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.agent_outputs import ChartSpec, Metric, QueryOutput

CardKind = Literal["chart", "number"]
CardSize = Literal["number", "wide", "half"]
#: rolling: refreshed every day, its period moves with the data; fixed: stays as it is.
PeriodMode = Literal["rolling", "fixed"]
MAX_CARD_TITLE = 120
MAX_BRIEF = 300


class CardContent(BaseModel):
    """What a card keeps of its analysis (app.dashboard_cards.content): a copy, made when it was added."""

    chart: ChartSpec | None = None  # kind chart
    metric: Metric | None = None  # kind number
    query: QueryOutput | None = Field(
        default=None, description="The query behind it: the SQL that ran and, for a chart, the rows it draws.")


class CardEdit(BaseModel):
    """What a person changed on a card (app.dashboard_cards.edit). None: as it was added."""

    chart: ChartSpec | None = None  # another title, type, columns or colours; drawn from the same rows
    title: str | None = None  # another name for a number
    brief: str = ""  # what the insight of this card should look at
    period: PeriodMode | None = None  # None: code decides (cards.py)

    def apply(self, content: CardContent) -> CardContent:
        """The card as the page shows it."""
        metric = content.metric
        if metric is not None and self.title is not None:
            metric = metric.model_copy(update={"description": self.title})
        return content.model_copy(update={"chart": self.chart or content.chart, "metric": metric})


class CardResult(BaseModel):
    """The newest refresh of a card (app.dashboard_cards.result): its own SQL, run again with moved dates."""

    query: QueryOutput | None = None  # None: no refresh has worked yet, the numbers are those of the analysis
    metric: Metric | None = None  # kind number
    at: dt.datetime | None = None  # when these numbers were calculated
    data_end: dt.date | None = None  # the newest day of the data source at that moment
    previous: Metric | None = None  # kind number: the last different value before this one
    previous_end: dt.date | None = None  # and the newest day of the data then
    tried_at: dt.datetime  # of the last attempt, also when it failed
    error: str | None = None  # why the last attempt failed; the numbers before it stay


class CardInsight(BaseModel):
    """What the LLM wrote about the numbers of a card (app.dashboard_cards.insight)."""

    text: str | None  # None: it named a number that is not in the data, so it is not shown
    title: str | None = None  # a chart: a title that stays true, when the old one named a period or a change
    brief: str = ""  # the brief it followed
    basis: str  # fingerprint of the numbers it is about; with other numbers it is out of date
    at: dt.datetime


class NextPeriod(BaseModel):
    """An example of how the period moves, shown before a person chooses."""

    data_end: dt.date = Field(description="Once the data goes up to this day ...")
    start: dt.date | None = Field(description="... the card covers the days from here ...")
    end: dt.date = Field(description="... to here.")


class CardPeriod(BaseModel):
    """The days a card covers, and whether they move with the data."""

    mode: PeriodMode
    can_roll: bool = Field(description="False: it can only stay as it is, see `why`.")
    why: str | None = None
    start: dt.date | None = Field(description="None: from the beginning of the data, or not known.")
    end: dt.date | None = Field(description="The last day it covers; None: not known.")
    next: NextPeriod | None = Field(default=None, description="Rolling: the next time the period moves.")


class CardChange(BaseModel):
    """One card in a save of the Edit mode. A field that is left out stays as it is."""

    id: UUID
    chart: ChartSpec | None = Field(default=None, description="A chart card: the chart as it should look.")
    title: str | None = Field(default=None, min_length=1, max_length=MAX_CARD_TITLE,
                              description="A number card: its name.")
    brief: str | None = Field(default=None, max_length=MAX_BRIEF,
                              description="What the insight of this card should look at. Empty: nothing special.")
    period: PeriodMode | None = Field(default=None, description="rolling: keep it up to date; fixed: keep it as it is.")


class DashboardSummary(BaseModel):
    """A dashboard in the list."""

    id: UUID
    title: str
    card_count: int
    updated_at: dt.datetime


class DashboardCardView(BaseModel):
    """A card on the page, with where it comes from."""

    id: UUID
    kind: CardKind
    size: CardSize = Field(description="The place code gives it: number (a tile), wide (a full row) or half.")
    chart: ChartSpec | None
    metric: Metric | None
    query: QueryOutput | None
    brief: str = Field(description="What the insight of this card should look at; empty: nothing special.")
    insight: str | None = Field(description="One or two sentences about the newest numbers. None: none written.")
    period: CardPeriod
    refresh_error: str | None = Field(description="Why the last refresh of this card failed; it shows its older numbers.")
    dataset: str
    dataset_name: str = Field(description="The data source of this card; a dashboard can mix several.")
    data_at: dt.datetime = Field(description="When the numbers were calculated.")
    analysis_id: UUID
    analysis_title: str | None = Field(description="None: the analysis was deleted; the card keeps its result.")
    run_id: UUID


class DashboardView(BaseModel):
    """What the dashboard page needs. The cards are in the order of the page."""

    id: UUID
    title: str
    created_at: dt.datetime
    updated_at: dt.datetime
    refreshed_at: dt.datetime | None = Field(description="The last refresh of its cards. None: never.")
    refresh_due: bool = Field(description="Some numbers were not refreshed today: POST .../refresh does it.")
    insights_due: bool = Field(description="Numbers changed and nothing is written about them yet: POST .../insights.")
    cards: list[DashboardCardView]


class ChartResult(BaseModel):
    chart: ChartSpec
    added: bool = Field(description="It is on the dashboard already.")


class NumberResult(BaseModel):
    metric: Metric
    added: bool


class RunResults(BaseModel):
    """What a finished run offers to a dashboard: the charts and key numbers of its report."""

    run_id: UUID
    analysis_id: UUID
    analysis_title: str
    question: str | None = Field(description="What was asked in the chat; None for the analysis itself.")
    dataset: str
    dataset_name: str
    data_at: dt.datetime
    charts: list[ChartResult]
    numbers: list[NumberResult]


class AvailableResults(BaseModel):
    items: list[RunResults]  # the last finished first
    more: bool = Field(description="There are older results that are not listed.")
