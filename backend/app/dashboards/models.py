"""Dashboards as people build them: a named list of cards, each a result of one of their analyses."""

import datetime as dt
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.models.agent_outputs import ChartSpec, Metric, QueryOutput

from .plan import DashboardPlan

CardKind = Literal["chart", "number"]
CardSize = Literal["number", "wide", "half"]
#: rolling: refreshed every day, its period moves with the data; fixed: stays as it is.
PeriodMode = Literal["rolling", "fixed"]
MAX_CARD_TITLE = 120
MAX_BRIEF = 300
DatePreset = Literal["last_7_days", "last_30_days", "last_90_days", "this_month", "last_month", "this_year",
                     "all_dates"]
DateUnit = Literal["day", "week", "month", "year"]


class DateFilter(BaseModel):
    """A period: a preset or "the last 4 weeks", both counted back from the newest day of each data
    source, or fixed days."""

    model_config = ConfigDict(frozen=True)

    preset: DatePreset | None = None
    last: int | None = Field(default=None, ge=1, le=999, description="With unit: the last 4 weeks.")
    unit: DateUnit | None = None
    start: dt.date | None = None
    end: dt.date | None = Field(default=None, description="The last day, included.")

    @model_validator(mode="after")
    def _one_way(self):
        ways = [self.preset is not None, self.last is not None or self.unit is not None,
                self.start is not None or self.end is not None]
        if sum(ways) > 1:
            raise ValueError("A date filter is a preset, a number of the last units, or two days: only one of them.")
        if (self.last is None) != (self.unit is None):
            raise ValueError("The last how many of what? A date filter needs both, last and unit.")
        if not (ways[0] or ways[1]) and (self.start is None or self.end is None):
            raise ValueError("A date filter needs its first and its last day.")
        if self.start and self.start > self.end:
            raise ValueError("The first day is after the last one.")
        return self

    @property
    def is_relative(self) -> bool:
        """Its days depend on how new the data is."""
        return self.start is None


class FieldFilter(BaseModel):
    """Only the rows with one of these values, e.g. branch: Khatai."""

    model_config = ConfigDict(frozen=True)

    field: str = Field(min_length=1, max_length=80, description="A name from GET /dashboards/{id}/filters.")
    values: tuple[Annotated[str, StringConstraints(min_length=1, max_length=200)], ...] = Field(
        min_length=1, max_length=50)

    @field_validator("values")
    @classmethod
    def _in_order(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(set(values)))


class Filters(BaseModel):
    """The filters of a dashboard, or of one card. Written in one way, so that equal filters are equal."""

    model_config = ConfigDict(frozen=True)

    date: DateFilter | None = None
    fields: tuple[FieldFilter, ...] = Field(default=(), max_length=10)
    slicer: Literal["day", "month", "year"] | None = Field(
        default=None, description="Of a dashboard: the steps of its date slicer. It filters nothing. None: the page decides.")

    @field_validator("fields")
    @classmethod
    def _once(cls, fields: tuple[FieldFilter, ...]) -> tuple[FieldFilter, ...]:
        if len({f.field for f in fields}) < len(fields):
            raise ValueError("A field can be filtered only once.")
        return tuple(sorted(fields, key=lambda f: f.field))

    def __bool__(self) -> bool:
        return self.date is not None or bool(self.fields)


class CardFilters(Filters):
    """The filters that act on one card: those of the dashboard, and its own where it sets some."""

    own_date: bool = False  # the period was set on the card itself

    @classmethod
    def merge(cls, dashboard: Filters, own: Filters) -> "CardFilters":
        """What a card sets itself wins on that card."""
        fields = {f.field: f for f in (*dashboard.fields, *own.fields)}
        return cls(date=own.date or dashboard.date, fields=tuple(fields.values()), own_date=own.date is not None)


class AppliedField(BaseModel):
    field: str
    label: str
    values: list[str]


class SkippedFilter(BaseModel):
    """A filter that does not fit a card, so the card is not changed by it."""

    filter: str = Field(description="The field, or date.")
    label: str
    why: str


class FilterOutcome(BaseModel):
    """What the filters did to a card."""

    start: dt.date | None = Field(default=None, description="With a date filter: the first day it kept.")
    end: dt.date | None = Field(default=None, description="And the last one.")
    fields: list[AppliedField] = Field(default_factory=list)
    skipped: list[SkippedFilter] = Field(default_factory=list)

    @property
    def applied(self) -> bool:
        return self.start is not None or bool(self.fields)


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
    filters: Filters = Filters()  # its own; they come on top of those of the dashboard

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
    filters: CardFilters = CardFilters()  # what these numbers were asked to be filtered by
    outcome: FilterOutcome = Field(default_factory=FilterOutcome)  # and what came of it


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
    filters: Filters = Field(description="The filters of this card itself.")
    filtered: FilterOutcome = Field(description="What its own filters and those of the dashboard did to it.")
    empty: bool = Field(description="There is no data for these filters.")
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
    filters: Filters = Field(description="The saved filters of the whole dashboard.")
    insights_due: bool = Field(description="Numbers changed and nothing is written about them yet: POST .../insights.")
    cards: list[DashboardCardView]
    plan: DashboardPlan | None = Field(description="What is built from a brief, and how far it is. None: nothing.")


class ChartClick(BaseModel):
    """A click on a bar or a point: the other cards show only this value, or the days behind it."""

    card_id: UUID
    value: str = Field(min_length=1, max_length=200, description="The value of the x column, as the rows have it.")


class ActiveFilters(BaseModel):
    """What the page filters by now. It is not stored: PUT /dashboards/{id}/filters does that."""

    filters: Filters = Field(default_factory=Filters, description="Of the whole dashboard.")
    cards: dict[UUID, Filters] = Field(default_factory=dict, max_length=100,
                                       description="Of single cards; a card that is left out has none.")
    click: ChartClick | None = None


class FilterField(BaseModel):
    """A field the dashboard can be filtered by."""

    name: str
    label: str
    values: list[str]
    more: bool = Field(description="There are more values than are listed.")
    sources: list[str] = Field(description="The names of the data sources that have it.")
    cards: list[UUID] = Field(description="The cards it fits.")


class ClickTarget(BaseModel):
    """What a click on a chart filters by."""

    filter: str = Field(description="The field, or date.")
    label: str


class FilterOptions(BaseModel):
    fields: list[FilterField]
    date_cards: list[UUID] = Field(description="The cards a date filter fits.")
    first_day: dt.date | None = Field(description="Of the data behind these cards, all data sources together.")
    last_day: dt.date | None
    clicks: dict[UUID, ClickTarget] = Field(description="The charts whose bars or points filter the others.")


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
