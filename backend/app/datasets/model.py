"""The dataset template: the business knowledge the agents need about one dataset.

A template is a TOML file (modules/<module>/datasets/<id>.toml). It holds no code
and no credentials, only what a data analyst would tell a new colleague:

- instructions: business rules ("sales count only completed checks")
- dimensions: what the data can be split by, with values and synonyms
- metrics: the agreed definitions of the numbers (net sales, average check)
- relationships: how the views join
- dates: which column of a view says when a row happened (the date filter of dashboards)
- verified_queries: questions with SQL that a person checked
- sample_questions: shown in the interface to get started
- quality_checks: known data problems to look for, as SQL that counts the
  rows with the problem (like dbt tests or Soda checks); the Data Quality Agent
  runs those that concern the views a question reads

The concepts follow the Open Semantic Interchange (OSI) semantic model and the
semantic models of Snowflake Cortex Analyst and Databricks Genie, so a template
can later be exported to (or imported from) those formats.

Every SQL text in a template passes the SQL guard and runs on the database in the
tests (tests/test_datasets.py): a template cannot teach the agents a wrong query.
"""

import datetime as dt
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

IDENTIFIER = r"^[a-z][a-z0-9_]*$"
ColumnName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Coverage(_Strict):
    """Where the period the data covers is read: min and max of one date column."""

    view: str = Field(pattern=IDENTIFIER)
    column: str = Field(pattern=IDENTIFIER)


class EventDate(_Strict):
    """A date column that says when a row happened: a date filter keeps the rows of its days.

    Not every date is one: menu_items.launched_on says when a dish was added, and a filter on the
    last 30 days must not hide the older dishes. A view can have several; the first is the usual one.
    """

    view: str = Field(pattern=IDENTIFIER)
    column: str = Field(pattern=IDENTIFIER)
    #: other columns of the view with the same date, and how exact they are, e.g. {"purchase_month": "month"}
    also: dict[str, Literal["day", "week", "month", "quarter", "year"]] = {}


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


class DatasetTemplate(_Strict):
    id: str = Field(pattern=IDENTIFIER, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=300)
    domain: str = Field(min_length=1, max_length=40)  # "retail", "banking", ...
    #: database: views in PostgreSQL (the TOML templates); file: an uploaded Excel/CSV file in DuckDB
    kind: Literal["database", "file"] = "database"
    schema_name: str = Field(alias="schema", pattern=IDENTIFIER)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    # Which database: the name of a connection (setting CONNECTIONS__<NAME>). None: ANALYTICS_DATABASE_URL.
    connection: str | None = Field(default=None, pattern=IDENTIFIER)
    allowed_views: list[str] | None = None  # None = every view the read-only role can read in the schema
    # Personal data, as "view.column" (names, phone numbers, identity codes). Nothing can read them: not the
    # AI model, not the screen, not an export. The best place is still the view: leave them out there.
    personal_columns: list[ColumnName] = []
    #: Columns that look like personal data by their name or values, and are not: no warning about them.
    not_personal_columns: list[ColumnName] = []
    coverage: Coverage | None = None
    dates: list[EventDate] = []
    freshness_days: int | None = Field(default=None, ge=1)  # the latest data should be at most this old
    instructions: list[str] = []
    dimensions: list[Dimension] = []
    metrics: list[Metric] = []
    relationships: list[Relationship] = []
    verified_queries: list[VerifiedQuery] = []
    quality_checks: list[QualityCheckSpec] = []
    masked_columns: list[str] = []  # an uploaded file: "table.column" with masked personal data
    sample_questions: list[str] = Field(default=[], max_length=6)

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
    def _personal_columns_are_not_used(self):
        personal = set(self.personal_columns)
        used = {f"{d.view}.{d.column}" for d in (*self.dimensions, *self.dates)}
        used |= {f"{r.from_view}.{r.from_column}" for r in self.relationships}
        used |= {f"{r.to_view}.{r.to_column}" for r in self.relationships}
        if self.coverage:
            used.add(f"{self.coverage.view}.{self.coverage.column}")
        if both := sorted(personal & used):
            raise ValueError(f"personal_columns are hidden and cannot be used in the template: {', '.join(both)}")
        if both := sorted(personal & set(self.not_personal_columns)):
            raise ValueError(f"both in personal_columns and not_personal_columns: {', '.join(both)}")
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

    def views_used(self) -> set[str]:
        """Every view the template names (they must all exist and be readable)."""
        views = {d.view for d in self.dimensions} | {m.view for m in self.metrics}
        views |= {r.from_view for r in self.relationships} | {r.to_view for r in self.relationships}
        views |= {d.view for d in self.dates}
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


def coverage_end(text: str) -> dt.date | None:
    """The latest day of a describe_coverage() sentence (the runs keep it in their activity log)."""
    found = re.search(r"latest day with data is (\d{4}-\d{2}-\d{2})", text)
    return dt.date.fromisoformat(found.group(1)) if found else None


def _as_date(value: dt.date) -> dt.date:
    return value.date() if isinstance(value, dt.datetime) else value


def _one_line(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()
