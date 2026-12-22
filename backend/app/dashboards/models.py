"""Dashboards as people build them: a named list of cards, each a result of one of their analyses."""

import datetime as dt
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.agent_outputs import ChartSpec, Metric, QueryOutput

CardKind = Literal["chart", "number"]
CardSize = Literal["number", "wide", "half"]


class CardContent(BaseModel):
    """What a card keeps of its analysis (app.dashboard_cards.content): a copy, made when it was added."""

    chart: ChartSpec | None = None  # kind chart
    metric: Metric | None = None  # kind number
    query: QueryOutput | None = Field(
        default=None, description="The query behind it: the SQL that ran and, for a chart, the rows it draws.")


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
