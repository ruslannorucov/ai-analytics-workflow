"""The dataset template: the business knowledge the agents need about one dataset.

A template is a TOML file (app/datasets/templates/<id>.toml). It holds no code
and no credentials, only what a data analyst would tell a new colleague:

- instructions: business rules ("sales count only completed checks")
- dimensions: what the data can be split by, with values and synonyms
- metrics: the agreed definitions of the numbers (net sales, average check)
- relationships: how the views join
- verified_queries: questions with SQL that a person checked
- sample_questions: shown in the interface to get started
- quality_checks: known data problems to look for, as SQL that counts the
  rows with the problem (like dbt tests or Soda checks); the Data Quality Agent
  runs those that concern the views a question reads
- dashboard: the daily dashboard of the dataset: its approved SQL and what is
  shown from it (app/dashboards computes it; no AI writes this SQL)

The concepts follow the Open Semantic Interchange (OSI) semantic model and the
semantic models of Snowflake Cortex Analyst and Databricks Genie, so a template
can later be exported to (or imported from) those formats.

Every SQL text in a template passes the SQL guard and runs on the database in the
tests (tests/test_datasets.py): a template cannot teach the agents a wrong query.
"""

import datetime as dt
import re
import zoneinfo
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

IDENTIFIER = r"^[a-z][a-z0-9_]*$"
#: What code puts into a dashboard query, always as DATE literals: the day shown, the
#: same weekdays before it (a list), and the first day of the window.
DASHBOARD_DATES = ("day", "usual_days", "first_day")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Coverage(_Strict):
    """Where the period the data covers is read: min and max of one date column."""

    view: str = Field(pattern=IDENTIFIER)
    column: str = Field(pattern=IDENTIFIER)


class Dimension(_Strict):
    name: str = Field(pattern=IDENTIFIER)
    view: str = Field(pattern=IDENTIFIER)
    column: str = Field(pattern=IDENTIFIER)
    description: str = Field(min_length=1)
    values: list[str] = []  # the possible values, when there are few
    synonyms: list[str] = []  # words users say for it, in any language


class Metric(_Strict):
    """One agreed number: SELECT <expression> FROM <schema>.<view> [WHERE <filter>]."""

    name: str = Field(pattern=IDENTIFIER)
    description: str = Field(min_length=1)
    view: str = Field(pattern=IDENTIFIER)
    expression: str = Field(min_length=1)
    filter: str | None = None
    unit: str | None = None  # "AZN", "%", "minutes", ...
    synonyms: list[str] = []


class Relationship(_Strict):
    """A join path: <from_view>.<from_column> = <to_view>.<to_column>."""

    from_view: str = Field(pattern=IDENTIFIER)
    from_column: str = Field(pattern=IDENTIFIER)
    to_view: str = Field(pattern=IDENTIFIER)
    to_column: str = Field(pattern=IDENTIFIER)
    cardinality: str = Field(pattern=r"^(one_to_one|one_to_many|many_to_one)$")
    description: str | None = None


class VerifiedQuery(_Strict):
    question: str = Field(min_length=3)
    sql: str = Field(min_length=10)


class QualityCheckSpec(_Strict):
    """A dataset-level data quality check: `sql` returns one row whose first column
    counts the rows with the problem (0 = pass)."""

    name: str = Field(pattern=IDENTIFIER)
    description: str = Field(min_length=1)  # what the counted rows are, e.g. "payments recorded twice"
    dimension: Literal["completeness", "uniqueness", "validity", "consistency", "timeliness"]
    views: list[str] = Field(min_length=1)  # the check runs when a question reads one of these views
    sql: str = Field(min_length=10)
    severity: Literal["info", "warning", "fail"] = "warning"  # the status when rows are found
    recommendation: str | None = None


class DashboardSql(_Strict):
    """An approved query of a dashboard. People approve it by reviewing the template."""

    purpose: str = Field(min_length=3)
    sql: str = Field(min_length=10)

    @field_validator("sql")
    @classmethod
    def _known_dates(cls, sql: str) -> str:
        used = re.findall(r"\{(.*?)\}", sql)
        unknown = sorted(set(used) - set(DASHBOARD_DATES))
        if unknown:
            raise ValueError(f"unknown placeholders: {', '.join(unknown)}; use {', '.join(DASHBOARD_DATES)}")
        if "day" not in used:
            raise ValueError("a dashboard query must use {day}: it shows one day")
        return sql


class DashboardKpi(_Strict):
    """A key number: a measure of the daily query, or one measure divided by another.

    Measures are sums that can be added over branches and days. A ratio such as the
    average check is divided after adding, never averaged from averages.
    """

    name: str = Field(pattern=IDENTIFIER)
    label: str = Field(min_length=1, max_length=40)
    measure: str = Field(pattern=IDENTIFIER)
    per: str | None = Field(default=None, pattern=IDENTIFIER)
    unit: str | None = None
    decimals: int = Field(default=0, ge=0, le=4)


class DashboardBreakdown(DashboardSql):
    """One measure split by something (hour, dish): the query returns scope, item, value, usual_total.

    value is the day shown; usual_total is the sum over {usual_days}.
    """

    name: str = Field(pattern=IDENTIFIER)
    title: str = Field(min_length=1, max_length=60)
    note: str | None = None  # what a reader must know about the numbers
    chart: Literal["line", "hbar"]
    unit: str | None = None
    order: list[str] = []  # the items in their order; empty: numbers and names ascending
    top: int | None = Field(default=None, ge=1, le=20)  # keep only the largest items
    total_of: str | None = Field(default=None, pattern=IDENTIFIER)  # the items must add up to this measure


class DashboardSpec(_Strict):
    """A daily dashboard: yesterday compared with a usual day (the same weekdays before it)."""

    id: str = Field(pattern=IDENTIFIER, max_length=60)
    title: str = Field(min_length=1, max_length=60)
    timezone: str  # decides which day "yesterday" is, e.g. "Asia/Baku"
    scope_label: str = Field(min_length=1, max_length=40)  # what `scope` in the queries is, e.g. "Branch"
    all_label: str = Field(min_length=1, max_length=40)  # all scopes together, e.g. "All branches"
    trend: str = Field(pattern=IDENTIFIER)  # the KPI drawn for the last four weeks
    daily: DashboardSql  # one row per day and scope: day, scope and the measures
    kpis: list[DashboardKpi] = Field(min_length=1, max_length=6)
    breakdowns: list[DashboardBreakdown] = Field(default=[], max_length=6)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, name: str) -> str:
        try:
            zoneinfo.ZoneInfo(name)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown timezone {name!r}") from None
        return name

    @model_validator(mode="after")
    def _names_fit(self):
        for kind, names in (("kpi", [k.name for k in self.kpis]), ("breakdown", [b.name for b in self.breakdowns])):
            if len(set(names)) != len(names):
                raise ValueError(f"duplicate {kind} names")
        if self.trend not in {k.name for k in self.kpis}:
            raise ValueError(f"trend {self.trend!r} is not one of the kpis")
        return self

    @property
    def measures(self) -> list[str]:
        """The columns the daily query must return besides day and scope."""
        names = [k.measure for k in self.kpis] + [k.per for k in self.kpis if k.per]
        return list(dict.fromkeys(names + [b.total_of for b in self.breakdowns if b.total_of]))


class DatasetTemplate(_Strict):
    id: str = Field(pattern=IDENTIFIER, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=300)
    domain: str = Field(min_length=1, max_length=40)  # "restaurant", "e-commerce", ...
    #: database: views in PostgreSQL (the TOML templates); file: an uploaded Excel/CSV file in DuckDB
    kind: Literal["database", "file"] = "database"
    schema_name: str = Field(alias="schema", pattern=IDENTIFIER)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    allowed_views: list[str] | None = None  # None = every view the read-only role can read in the schema
    coverage: Coverage | None = None
    freshness_days: int | None = Field(default=None, ge=1)  # the latest data should be at most this old
    instructions: list[str] = []
    dimensions: list[Dimension] = []
    metrics: list[Metric] = []
    relationships: list[Relationship] = []
    verified_queries: list[VerifiedQuery] = []
    quality_checks: list[QualityCheckSpec] = []
    sample_questions: list[str] = Field(default=[], max_length=6)
    dashboard: DashboardSpec | None = None

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @field_validator("sample_questions")
    @classmethod
    def _short_questions(cls, questions: list[str]) -> list[str]:
        for question in questions:
            if not 3 <= len(question) <= 160:
                raise ValueError(f"sample question must be 3-160 characters: {question!r}")
        return questions

    @model_validator(mode="after")
    def _unique_names(self):
        for kind, names in (("dimension", [d.name for d in self.dimensions]),
                            ("metric", [m.name for m in self.metrics]),
                            ("quality check", [q.name for q in self.quality_checks])):
            duplicates = sorted({n for n in names if names.count(n) > 1})
            if duplicates:
                raise ValueError(f"duplicate {kind} names: {', '.join(duplicates)}")
        return self

    @model_validator(mode="after")
    def _dashboard_has_coverage(self):
        if self.dashboard and self.coverage is None:
            raise ValueError("a dashboard needs [coverage]: it says which days have data")
        return self

    # -- SQL built from the template (checked by the SQL guard like any other query) --

    def metric_sql(self, metric: Metric) -> str:
        where = f" WHERE {metric.filter}" if metric.filter else ""
        return f"SELECT {metric.expression} AS {metric.name} FROM {self.schema_name}.{metric.view}{where}"

    def coverage_sql(self) -> str | None:
        if self.coverage is None:
            return None
        column = self.coverage.column
        return (f"SELECT min({column}) AS first_day, max({column}) AS last_day "
                f"FROM {self.schema_name}.{self.coverage.view}")

    def period_sql(self, until: dt.date) -> str:
        """The first and the last day with data, ignoring everything after `until` (today is not complete yet)."""
        column = self.coverage.column
        return (f"SELECT min({column}) AS first_day, max({column}) AS last_day "
                f"FROM {self.schema_name}.{self.coverage.view} WHERE {column} <= DATE '{until.isoformat()}'")

    def views_used(self) -> set[str]:
        """Every view the template names (they must all exist and be readable)."""
        views = {d.view for d in self.dimensions} | {m.view for m in self.metrics}
        views |= {r.from_view for r in self.relationships} | {r.to_view for r in self.relationships}
        if self.coverage:
            views.add(self.coverage.view)
        for check in self.quality_checks:
            views |= set(check.views)
        return views

    # -- prompt text -------------------------------------------------------------------

    def to_prompt(self, *, with_examples: bool = True) -> str:
        """The business context as compact text for an LLM prompt.

        with_examples=False leaves out the verified SQL (the Orchestrator plans, it
        does not write SQL, so it does not need them).
        """
        lines = [f"Dataset: {self.name} ({self.domain}). {self.description}"]
        if self.currency:
            lines.append(f"Money amounts are in {self.currency}.")
        if self.instructions:
            lines += ["", "Business rules:"] + [f"- {rule}" for rule in self.instructions]
        if self.metrics:
            lines += ["", "Metric definitions (use exactly these when the question names them):"]
            for m in self.metrics:
                unit = f" [{m.unit}]" if m.unit else ""
                also = f" Also called: {', '.join(m.synonyms)}." if m.synonyms else ""
                where = f" WHERE {m.filter}" if m.filter else ""
                lines.append(f"- {m.name}{unit}: {m.description}{also}")
                lines.append(f"  = {m.expression} FROM {self.schema_name}.{m.view}{where}")
        if self.dimensions:
            lines += ["", "Dimensions:"]
            for d in self.dimensions:
                values = f" Values: {', '.join(d.values)}." if d.values else ""
                also = f" Also called: {', '.join(d.synonyms)}." if d.synonyms else ""
                lines.append(f"- {d.name} ({d.view}.{d.column}): {d.description}{values}{also}")
        if self.relationships:
            lines += ["", "Joins:"]
            for r in self.relationships:
                note = f" ({r.description})" if r.description else ""
                lines.append(f"- {r.from_view}.{r.from_column} = {r.to_view}.{r.to_column}, "
                             f"{r.cardinality.replace('_', '-')}{note}")
        if with_examples and self.verified_queries:
            lines += ["", "Verified example queries (correct SQL for similar questions):"]
            for q in self.verified_queries:
                lines += [f"Q: {q.question}", _one_line(q.sql)]
        return "\n".join(lines) + "\n"


def describe_coverage(first: dt.date | None, last: dt.date | None) -> str | None:
    """The data period as a sentence for the Orchestrator, with the incomplete months named."""
    if first is None or last is None:
        return None
    first, last = _as_date(first), _as_date(last)
    text = f"The data covers {first.isoformat()} to {last.isoformat()} (the latest day with data is {last.isoformat()})."
    if first.day != 1:
        text += f" {first:%B %Y} is incomplete: the data starts on day {first.day}."
    if (last + dt.timedelta(days=1)).month == last.month:
        text += f" {last:%B %Y} is incomplete: it has data only up to day {last.day}."
    return text


def _as_date(value: dt.date) -> dt.date:
    return value.date() if isinstance(value, dt.datetime) else value


def _one_line(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()
