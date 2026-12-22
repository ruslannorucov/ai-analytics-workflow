"""The numbers of a dashboard for one day, as stored in a snapshot and returned by the API."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

from app.models.agent_outputs import QualityCheck


class KpiValue(BaseModel):
    name: str
    label: str
    unit: str | None
    decimals: int
    value: float | None = Field(description="The day shown. None: no sales were recorded.")
    usual: float | None = Field(description="A usual day. None: too few days to compare with.")
    change_pct: float | None


class TrendPoint(BaseModel):
    day: dt.date
    value: float | None = Field(description="None: no sales were recorded that day.")


class BreakdownItem(BaseModel):
    item: str
    value: float
    usual: float | None
    change_pct: float | None


class Breakdown(BaseModel):
    name: str
    title: str
    note: str | None
    chart: Literal["line", "hbar"]
    unit: str | None
    items: list[BreakdownItem]


class ScopeNumbers(BaseModel):
    """Everything the page shows for one choice of the filter: all branches, or one."""

    name: str | None = Field(description="None: all scopes together.")
    label: str
    has_data: bool = Field(description="False: no sales were recorded on this day.")
    usual_days: int = Field(description="How many of the usual days the comparison rests on; 0: no comparison.")
    kpis: list[KpiValue]
    trend: list[TrendPoint]
    breakdowns: list[Breakdown]


class DashboardQuery(BaseModel):
    """An approved query that ran, shown on the page."""

    name: str
    purpose: str
    sql: str
    row_count: int
    duration_ms: int


class DashboardNumbers(BaseModel):
    """One day of a dashboard: what a snapshot stores."""

    day: dt.date
    weekday: str  # "Monday"
    usual_days: list[dt.date]
    trend_title: str
    scopes: list[ScopeNumbers]  # all together first, then each one by name
    missing: list[str] = Field(description="Scopes that normally sell on this weekday but have no sales on the day.")
    not_compared: list[str] = Field(description="Scopes with sales but too few usual days: not part of the change.")
    checks: list[QualityCheck]
    queries: list[DashboardQuery]
    complete: bool = Field(description="False: something is missing, so the numbers are computed again later.")


class DashboardSummary(BaseModel):
    """A dashboard in the list."""

    id: str
    title: str
    dataset: str
    dataset_name: str
    latest_day: dt.date | None = Field(description="The newest day that was computed. None: not opened yet.")
    updated_at: dt.datetime | None


class DashboardView(BaseModel):
    """What the dashboard page needs for one day."""

    id: str
    title: str
    dataset: str
    dataset_name: str
    scope_label: str
    first_day: dt.date = Field(description="The first day that can be opened.")
    latest_day: dt.date = Field(description="The latest day with data.")
    expected_day: dt.date = Field(description="Yesterday, in the timezone of the dataset.")
    notice: str | None = Field(description="A sentence for the reader when yesterday's data is not there.")
    updated_at: dt.datetime
    numbers: DashboardNumbers
