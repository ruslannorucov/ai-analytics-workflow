"""Dashboards as people build them: a named list of cards, each a result of one of their analyses."""

import datetime as dt
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.agent_outputs import ChartSpec, Metric, QueryOutput

CardKind = Literal["chart", "number"]
CardSize = Literal["number", "wide", "half"]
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
    brief: str = ""  # what the insight of this card should look at (written by the daily refresh, step 4)

    def apply(self, content: CardContent) -> CardContent:
        """The card as the page shows it."""
        metric = content.metric
        if metric is not None and self.title is not None:
            metric = metric.model_copy(update={"description": self.title})
        return content.model_copy(update={"chart": self.chart or content.chart, "metric": metric})


class CardChange(BaseModel):
    """One card in a save of the Edit mode. A field that is left out stays as it is."""

    id: UUID
    chart: ChartSpec | None = Field(default=None, description="A chart card: the chart as it should look.")
    title: str | None = Field(default=None, min_length=1, max_length=MAX_CARD_TITLE,
                              description="A number card: its name.")
    brief: str | None = Field(default=None, max_length=MAX_BRIEF,
                              description="What the insight of this card should look at. Empty: nothing special.")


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
