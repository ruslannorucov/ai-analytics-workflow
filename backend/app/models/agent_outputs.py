"""Structured agent outputs (roadmap addition B).

Every agent returns an AgentResult: a fixed envelope (status, summary, error,
next_action) around a typed payload. Agents never pass free-form dicts or raw
DataFrames to each other: the next agent, the run history and the UI all read
the same validated shapes.

    Orchestrator       -> OrchestratorOutput   (payload: AnalysisPlan)
    SQL & Data Agent   -> SqlAnalysisOutput    (payload: SqlAnalysisResult)
    Data Quality Agent -> DataQualityOutput    (payload: QualityReport, filled by code only)
    Insight Agent      -> InsightOutput        (payload: InsightReport)

In Phase 4 the LLM fills AnalysisPlan and InsightReport through structured
output (with_structured_output); the Field descriptions below are what the LLM
reads, so they are written as instructions. SqlAnalysisResult is filled by our
own code from real query results.
"""

import datetime as dt
import math
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.datasource import QueryResult

from .enums import NodeId

# Summary of a plan that says no: the data cannot answer the question (not an error of the run).
UNANSWERABLE = "The question cannot be answered with the approved data."

# A value that is safe to store as JSON, show in the UI and put in an LLM prompt.
JsonScalar = str | int | float | bool | None

CHART_ROWS = 400  # rows of a result kept for charts (a daily series of a year)
CHART_CELLS = 4000  # and at most this many values


class _Model(BaseModel):
    # Unknown fields are an error, not silently ignored: a typo in an agent's
    # output fails validation instead of losing data.
    model_config = ConfigDict(extra="forbid")


# -- envelope ---------------------------------------------------------------------


class AgentStatus(StrEnum):
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"  # produced a result, but a human should check it
    FAILED = "failed"


class NextAction(StrEnum):
    """What the workflow should do after this agent."""

    CONTINUE = "continue"  # go to the next node
    RETRY = "retry"  # run this node again (e.g. regenerate rejected SQL)
    AWAIT_HUMAN = "await_human"  # pause until a person decides
    STOP = "stop"  # end the run


class AgentResult(_Model):
    """Common envelope of every agent's output. Use the per-agent subclasses."""

    agent: NodeId
    status: AgentStatus
    summary: str = Field(min_length=1, max_length=500, description="One or two sentences for the workflow UI.")
    next_action: NextAction
    error: str | None = Field(default=None, description="What went wrong, when status is failed.")
    payload: BaseModel | None = None

    @model_validator(mode="after")
    def _status_matches_content(self):
        if self.status is AgentStatus.FAILED:
            if not self.error:
                raise ValueError("a failed result must explain the error")
            if self.next_action is NextAction.CONTINUE:
                raise ValueError("a failed result cannot continue to the next node")
        elif self.payload is None:
            raise ValueError(f"a {self.status.value} result must carry a payload")
        return self


# -- Orchestrator -------------------------------------------------------------------


class PlanStep(_Model):
    step_id: int = Field(ge=1, description="Step number, starting at 1.")
    agent: Literal[NodeId.SQL_ANALYSIS, NodeId.INSIGHT] = Field(description="Agent that performs this step.")
    task: str = Field(min_length=1, description="What the agent must do, in one or two sentences.")
    depends_on: list[int] = Field(default_factory=list, description="step_id values this step needs first.")


class RelationshipCheck(_Model):
    first_measure: str = Field(min_length=1, description="First measure in plain words, e.g. 'late delivery rate'.")
    second_measure: str = Field(min_length=1, description="Second measure in plain words, e.g. 'average review score'.")
    across: str = Field(min_length=1, description="What the two measures are compared across, e.g. 'product categories'.")


class AnalysisPlan(_Model):
    objective: str = Field(min_length=1, description="The user's question restated as a precise analytical goal.")
    steps: list[PlanStep] = Field(min_length=1, description="Ordered steps to reach the objective.")
    required_views: list[str] = Field(
        default_factory=list, description="Approved views the analysis is expected to read."
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Interpretations made, e.g. which dates 'last three months' means in this dataset.",
    )
    relationship_checks: list[RelationshipCheck] = Field(
        default_factory=list,
        max_length=3,
        description="Pairs of measures whose relationship the question asks about (is X related to Y, does X "
                    "affect Y). A correlation is computed only for these. Empty when the question asks for a "
                    "distribution, a total, a ranking or a trend.",
    )

    @model_validator(mode="after")
    def _steps_are_ordered(self):
        if not any(step.agent == NodeId.SQL_ANALYSIS for step in self.steps):
            raise ValueError("the plan needs at least one sql_analysis step: the insight step works on its data")
        seen: set[int] = set()
        for step in self.steps:
            if step.step_id in seen:
                raise ValueError(f"duplicate step_id {step.step_id}")
            unknown = [d for d in step.depends_on if d not in seen]
            if unknown:
                raise ValueError(f"step {step.step_id} depends on {unknown}, which do not come before it")
            seen.add(step.step_id)
        return self


class CapabilityGap(_Model):
    """A part of the request the platform cannot do (stored in app.capability_gaps)."""

    request: str = Field(min_length=1, max_length=300, description="The part of the request, in a few words.")
    kind: Literal["capability", "data", "not_allowed"] = Field(
        description="capability: the platform lacks the feature (e.g. forecasts, Excel files, emails). "
                    "data: the approved views do not hold the data. "
                    "not_allowed: changing or deleting data, or personal data.")
    reason: str = Field(min_length=1, max_length=400, description="Why it cannot be done, in one sentence.")


# -- Excel Agent ------------------------------------------------------------------------


class FileTable(_Model):
    """One sheet of an uploaded file, as the Excel Agent found it in DuckDB."""

    name: str
    sheet: str | None = None
    rows: int = Field(ge=0)
    columns: int = Field(ge=0)
    period: str | None = None  # first and last date of its date column, when it has one


class MaskedField(_Model):
    table: str
    column: str
    kind: str  # email, phone, card, iban, id_document, address, name


class FileProfile(_Model):
    """What the Excel Agent passes to the Orchestrator: the file's tables and its masked personal data."""

    file_name: str
    tables: list[FileTable]
    masked: list[MaskedField] = Field(default_factory=list)


class ExcelOutput(AgentResult):
    agent: Literal[NodeId.EXCEL] = NodeId.EXCEL
    payload: FileProfile | None = None


class OrchestratorOutput(AgentResult):
    agent: Literal[NodeId.ORCHESTRATOR] = NodeId.ORCHESTRATOR
    payload: AnalysisPlan | None = None
    # Filled by code from the plan, never by the LLM: the agents that will run, in order.
    route: list[NodeId] = Field(default_factory=list)
    capability_gaps: list[CapabilityGap] = Field(default_factory=list)


# -- SQL & Data Analysis Agent -----------------------------------------------------------


class QueryOutput(_Model):
    """One executed query, summarised: columns, row count and a few sample rows."""

    purpose: str = Field(min_length=1, description="What this query answers.")
    sql: str = Field(description="The SQL that actually ran (after the SQL guard).")
    columns: list[str]
    row_count: int = Field(ge=0)
    hit_row_limit: bool = Field(description="True when the result was cut at the row limit.")
    duration_ms: int = Field(ge=0)
    sample_rows: list[dict[str, JsonScalar]] = Field(default_factory=list)
    chart_rows: list[dict[str, JsonScalar]] = Field(
        default_factory=list,
        description="More rows for charts (up to CHART_ROWS) when the sample does not hold them all; never in prompts.",
    )

    @property
    def rows_for_charts(self) -> list[dict[str, JsonScalar]]:
        return self.chart_rows or self.sample_rows

    @classmethod
    def from_query_result(cls, purpose: str, result: QueryResult, sample_size: int = 10) -> "QueryOutput":
        """Summarise a Data Source QueryResult without passing every row along."""
        sample = [
            {column: to_json_scalar(value) for column, value in zip(result.columns, row)}
            for row in result.rows[:sample_size]
        ]
        # A daily series of a year does not fit the sample: charts get up to CHART_ROWS rows
        # (fewer for wide results), stored with the run so a report never queries again.
        limit = min(CHART_ROWS, CHART_CELLS // max(1, len(result.columns)))
        chart = [] if len(result.rows) <= len(sample) else [
            {column: to_json_scalar(value) for column, value in zip(result.columns, row)}
            for row in result.rows[:limit]
        ]
        return cls(
            purpose=purpose,
            sql=result.sql,
            columns=list(result.columns),
            row_count=result.row_count,
            hit_row_limit=result.hit_row_limit,
            duration_ms=result.duration_ms,
            sample_rows=sample,
            chart_rows=chart,
        )


class Metric(_Model):
    """A number computed from the data (with Pandas or SQL), e.g. late delivery rate."""

    name: str = Field(min_length=1, description="Short identifier, e.g. late_rate_2018_08.")
    value: JsonScalar
    unit: str | None = Field(default=None, description="e.g. %, days, orders, BRL.")
    description: str | None = None


class SqlAnalysisResult(_Model):
    queries: list[QueryOutput] = Field(min_length=1)
    metrics: list[Metric] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list, description="Data caveats noticed during the analysis.")


class SqlAnalysisOutput(AgentResult):
    agent: Literal[NodeId.SQL_ANALYSIS] = NodeId.SQL_ANALYSIS
    payload: SqlAnalysisResult | None = None


# -- Data Quality Agent -----------------------------------------------------------------

QualityDimension = Literal["completeness", "uniqueness", "validity", "consistency", "timeliness"]


class QualityCheck(_Model):
    """One data quality check and its outcome (computed by code, never by the LLM)."""

    name: str = Field(min_length=1)
    dimension: QualityDimension
    status: Literal["pass", "info", "warning", "fail"]
    scope: str = Field(description="What was checked: a query purpose, or 'dataset'.")
    detail: str
    recommendation: str | None = None
    failing_rows: int | None = Field(default=None, ge=0)


class QualityReport(_Model):
    checks: list[QualityCheck]

    def count(self, status: str) -> int:
        return sum(1 for check in self.checks if check.status == status)

    @property
    def problems(self) -> list[QualityCheck]:
        """Checks that are not a plain pass, worst first."""
        order = {"fail": 0, "warning": 1, "info": 2}
        return sorted((c for c in self.checks if c.status != "pass"), key=lambda c: order[c.status])


class DataQualityOutput(AgentResult):
    agent: Literal[NodeId.DATA_QUALITY] = NodeId.DATA_QUALITY
    payload: QualityReport | None = None


# -- Insight Agent ----------------------------------------------------------------------


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class VerifiedFinding(_Model):
    """A statement the data shows directly."""

    statement: str = Field(min_length=1)
    evidence: list[str] = Field(
        min_length=1, description="Metric names or query purposes from the analysis that prove the statement."
    )


class Hypothesis(_Model):
    """A possible explanation the data does not prove."""

    statement: str = Field(min_length=1)
    rationale: str = Field(min_length=1, description="Why it is plausible, given the findings.")
    how_to_verify: str = Field(min_length=1, description="Which data or analysis would confirm or reject it.")
    confidence: Confidence


ChartHue = Literal["green", "blue", "orange", "purple", "red", "teal", "gray"]


class ChartColors(_Model):
    """How a chart is coloured (app/agents/chart_colors.py). Every colour comes from checked ramps.

    series      one colour per value column (hues, in the order of y); no hues: the default palette
    by_value    each bar shaded by its value on one hue (a gradient: darker = higher, or lower)
    highlight   the named categories, or the top or bottom n bars, in the hue; the rest gray
    diverging   positive values in the first hue, negative in the second, zero gray
    """

    mode: Literal["series", "by_value", "highlight", "diverging"] = Field(description=(
        "series: one colour per value column; by_value: shade bars light to dark by value; highlight: colour "
        "some bars and make the rest gray; diverging: one colour for positive and one for negative values."))
    hues: list[ChartHue] = Field(default_factory=list, max_length=3, description=(
        "series: a hue per value column, in order (empty: the default palette); by_value and highlight: one hue; "
        "diverging: [positive, negative] (default blue and red)."))
    order: Literal["high_dark", "low_dark"] = Field(
        default="high_dark", description="by_value: which end is darkest, the highest or the lowest values.")
    highlight: list[str] = Field(default_factory=list, max_length=20, description=(
        "highlight: the x values (categories or dates) to colour, copied exactly as in the data."))
    top: int | None = Field(default=None, ge=1, le=10, description="highlight: colour the n highest values.")
    bottom: int | None = Field(default=None, ge=1, le=10, description="highlight: colour the n lowest values.")


class ChartSpec(_Model):
    """One chart of a query result: the Insight Agent chooses it, our code checks and draws it."""

    query: str = Field(min_length=1, description="The purpose of the query to chart, copied exactly.")
    type: Literal["line", "bar", "hbar"] = Field(
        description="line: change over time (x is a date or period); bar: compare a few categories; "
                    "hbar: rank many categories or long names."
    )
    x: str = Field(min_length=1, description="The column for the dates or categories, copied exactly.")
    y: list[str] = Field(min_length=1, max_length=3,
                         description="1 to 3 numeric columns on the same scale (e.g. two money amounts), copied exactly.")
    title: str = Field(min_length=1, max_length=90,
                       description="The chart's message as a short title, in the language of the question.")
    caption: str = Field(default="", max_length=240, description=(
        "One sentence on what the reader should see in the chart, in the language of the question. "
        "No number that is not on the chart."))
    benchmark: str | None = Field(default=None, description=(
        "Line charts: the column of y that the others are compared with, e.g. the same month of the year "
        "before or a target, copied exactly. It is drawn as a dashed line. Leave empty when there is none."))
    colors: ChartColors | None = Field(default=None, description=(
        "How to colour the chart; leave empty for the default colours."))


class InsightReport(_Model):
    headline: str = Field(min_length=1, description="One-sentence answer to the user's question.")
    answer: str = Field(min_length=1, description="Business-oriented explanation in a few short paragraphs.")
    verified_findings: list[VerifiedFinding] = Field(description="Only statements backed by the analysis results.")
    hypotheses: list[Hypothesis] = Field(default_factory=list, description="Possible causes not proven by the data.")
    recommendations: list[str] = Field(
        default_factory=list, description="Concrete business actions that follow from the findings."
    )
    limitations: list[str] = Field(default_factory=list, description="What the data cannot tell.")
    follow_up_questions: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="Up to 3 short next questions the user could ask, answerable with the same data.",
    )
    charts: list[ChartSpec] = Field(
        default_factory=list,
        max_length=2,
        description=(
            "Up to 2 charts that show the main findings, from the query results listed. Leave empty when a "
            "chart would not help (e.g. a single number)."
        ),
    )
    chat_invitation: str = Field(
        default="",
        max_length=160,
        description=(
            "One short, friendly sentence that invites the user to ask their analyst follow-up questions "
            "about this result in the chat, in the language of the question."
        ),
    )


class FindingCheck(_Model):
    """Our code's check of the numbers in one verified finding (app/agents/number_check.py)."""

    finding: int = Field(ge=0, description="Index in verified_findings.")
    checked: list[str] = Field(default_factory=list, description="Numbers found in the cited evidence.")
    found_elsewhere: list[str] = Field(
        default_factory=list, description="Numbers not in the cited evidence but elsewhere in the same analysis."
    )
    unmatched: list[str] = Field(default_factory=list, description="Numbers found nowhere in the analysis.")


class InsightOutput(AgentResult):
    agent: Literal[NodeId.INSIGHT] = NodeId.INSIGHT
    payload: InsightReport | None = None
    # Filled by code after the LLM answered, never by the LLM (not part of InsightReport).
    finding_checks: list[FindingCheck] = Field(default_factory=list)
    # The charts that can really be drawn: the report's choice checked against the data, or our
    # code's suggestion when it chose none (app/agents/charts.py).
    charts: list[ChartSpec] = Field(default_factory=list)


# -- helpers ----------------------------------------------------------------------------


def to_json_scalar(value: Any) -> JsonScalar:
    """Convert a database value (Decimal, date, UUID, ...) to a JSON-safe value."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return to_json_scalar(float(value))
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return value.total_seconds()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    return str(value)
