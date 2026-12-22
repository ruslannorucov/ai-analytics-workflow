"""Records of the run history tables (schema app), as returned by RunRepository.

The API returns these models directly, so the JSON the browser receives has
exactly the shape of the stored history.
"""

import datetime as dt
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.enums import RunStatus, StepStatus


class _Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Analysis(_Record):
    """What a user asked for (app.analyses): a brief about one dataset. Its runs are its calculations."""

    id: UUID
    title: str
    brief: str
    dataset: str | None  # None only for the chat of a dashboard: its cards name their own
    kind: str  # analysis | dashboard (the chat of a dashboard, without runs)
    created_at: dt.datetime
    # Started from the chat of the fixed daily dashboard of December 2026, which is gone.
    dashboard: str | None = None
    dashboard_day: dt.date | None = None
    # The dashboard (app.dashboards) it was started for, with "Add chart" or in its chat;
    # for a chat (kind dashboard): the dashboard it is about.
    for_dashboard_id: UUID | None = None
    plan_approved: bool = False  # its brief was approved in the plan of a dashboard: only its SQL is asked about


class AnalysisSummary(Analysis):
    """An analysis in the history list, shown by its main result.

    status: of the run that works now; else of the newest run with a result (the run of the
    brief before a chat calculation); else of the newest try. A chat calculation that failed
    does not turn a finished analysis into a failed one: last_problem says it instead.
    """

    run_count: int
    status: RunStatus
    not_possible: bool  # status is failed because the data cannot answer the brief
    last_problem: str | None  # there is a result, but the newest run has none: failed | cancelled | rejected | not_possible
    updated_at: dt.datetime  # when its latest run was created


class AnalysisMessage(_Record):
    """One message of an analysis chat (app.analysis_messages)."""

    id: int
    analysis_id: UUID
    seq: int
    role: str  # user | assistant
    kind: str  # question | answer | clarification | offer | calculation | chart_edit | final_report | new_analysis | error
    content: str
    run_id: UUID | None  # the calculation this message started
    details: dict[str, Any] | None
    model: str | None
    total_tokens: int
    created_at: dt.datetime


class Upload(_Record):
    """An uploaded Excel/CSV file, stored as a dataset (app.uploads). The data itself is read separately."""

    id: str  # file_<12 hex>: the dataset id of analyses about it
    name: str
    filename: str
    size_bytes: int
    profile: dict[str, Any]  # tables, columns, masked personal data (app/uploads/store.py)
    data_bytes: int
    created_at: dt.datetime


class FinalReport(_Record):
    """A version of the final report of an analysis (app.final_reports): the Report Agent's text."""

    analysis_id: UUID
    version: int
    run_ids: list[UUID]  # the results it combines, in section order
    content: dict[str, Any]  # FinalReportText (app/reports/final.py)
    source: str  # button | chat
    model: str
    created_at: dt.datetime


class Dashboard(_Record):
    """A dashboard a person built (app.dashboards)."""

    id: UUID
    title: str
    created_at: dt.datetime
    updated_at: dt.datetime
    insights_at: dt.datetime | None  # when its insights were last asked for
    filters: dict[str, Any] | None  # the saved filters (Filters in app/dashboards/models.py)
    plan: dict[str, Any] | None  # DashboardPlan (app/dashboards/plan.py): built from a brief
    card_count: int


class DashboardCard(_Record):
    """A result of an analysis on a dashboard (app.dashboard_cards), copied when it was added."""

    id: UUID
    dashboard_id: UUID
    analysis_id: UUID
    analysis_title: str | None  # None: the analysis was deleted
    run_id: UUID
    dataset: str  # the data source of this card
    kind: str  # chart | number
    content: dict[str, Any]  # CardContent (app/dashboards/models.py)
    edit: dict[str, Any] | None  # CardEdit: what a person changed on the card
    result: dict[str, Any] | None  # CardResult: the newest refresh of its numbers
    insight: dict[str, Any] | None  # CardInsight: what the LLM wrote about them
    data_at: dt.datetime
    position: int
    place: int | None  # where the Dashboard Agent wants it; None: code decides
    width: str | None  # wide | half, of a chart
    created_at: dt.datetime


class RunOrigin(_Record):
    """What a card's run was about: decides how the dates of its SQL move (app/dashboards/period.py)."""

    question: str
    coverage: str | None  # describe_coverage(): the days its data covered at that time


class ReportEdit(_Record):
    """One saved version of the charts of a run's report (app.report_edits)."""

    run_id: UUID
    version: int
    charts: list[dict[str, Any]]  # ChartSpec dicts, checked by code before they were stored
    source: str  # panel | chat
    created_at: dt.datetime


class DashboardRef(_Record):
    """A dashboard by its name."""

    id: UUID
    title: str


class Run(_Record):
    id: UUID
    analysis_id: UUID
    seq: int  # order within the analysis; 1 = the run started from the brief
    trigger: str  # initial | chat | refresh
    question: str
    model: str
    dataset: str  # id of the dataset template the run analysed
    status: RunStatus
    created_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    duration_ms: int | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_estimate_usd: Decimal | None
    final_result: dict[str, Any] | None
    error: str | None


class RunStep(_Record):
    id: int
    run_id: UUID
    node_id: str
    attempt: int
    status: StepStatus
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    duration_ms: int | None
    prompt_tokens: int
    completion_tokens: int
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: str | None


class CapabilityGapRecord(_Record):
    """A part of a request the platform could not do (app.capability_gaps), with its run."""

    id: int
    run_id: UUID
    node_id: str
    kind: str
    request: str
    reason: str
    created_at: dt.datetime
    question: str
    dataset: str


class RunEvent(_Record):
    id: int
    run_id: UUID
    seq: int
    event_type: str
    node_id: str | None
    payload: dict[str, Any]
    created_at: dt.datetime


class RunOfAnalysis(_Record):
    """A run with the name of its analysis."""

    run: Run
    analysis_title: str


class FinishedRun(_Record):
    """A run with a result, and what its report is built from (see RunRepository.list_finished_runs)."""

    run: Run
    analysis_title: str
    steps: list[RunStep]  # the SQL agent's and the Insight Agent's
    edit: ReportEdit | None
