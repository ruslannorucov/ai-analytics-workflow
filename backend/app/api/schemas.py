"""Request and response bodies of the API (the stored records live in app/history/models.py)."""

import datetime as dt
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, model_validator

from app.auth import MIN_PASSWORD_LENGTH, Role, SetupState, User
from app.auth.password_rules import MAX_PASSWORD_LENGTH
from app.dashboards import (
    MAX_CARDS,
    ActiveFilters,
    CardChange,
    DashboardSummary,
    DashboardView,
    Filters,
    PeriodMode,
)
from app.history import (
    Analysis,
    AnalysisMessage,
    AnalysisSummary,
    CapabilityGapRecord,
    DashboardRef,
    Run,
    RunStep,
    Upload,
)
from app.history.repository import TITLE_LENGTH
from app.models.agent_outputs import ChartSpec
from app.personal_data import DatasetPersonalData
from app.reports import MAX_EDIT_CHARTS
from app.teams import FIRST_TEAM, Team


class RunCreate(BaseModel):
    question: str = Field(
        min_length=3,
        description="The analytical question in natural language.",
        examples=["Why did North branch sales drop in October 2026?"],
    )
    model: str | None = Field(default=None, description="LLM model for this run. Empty = the default model.")
    dataset: str | None = Field(
        default=None, description="Dataset to analyse (GET /datasets). Empty = the default dataset.",
        examples=["sales"],
    )


class AnalysisCreate(BaseModel):
    brief: str = Field(
        min_length=3,
        description="What to analyse: a question, or a few sentences of requirements.",
        examples=["Why did North branch sales drop in October 2026? Compare with the other branches."],
    )
    model: str | None = Field(default=None, description="LLM model for its runs. Empty = the default model.")
    dataset: str | None = Field(
        default=None, description="Dataset to analyse (GET /datasets). Empty = the default dataset.",
        examples=["sales"],
    )
    dashboard_id: UUID | None = Field(
        default=None, description='The dashboard it is started for ("Add chart"): its results are offered to it.')


class AnalysisUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=TITLE_LENGTH, description="A new name for the analysis.",
                       examples=["North branch: October drop"])


class BriefUpdate(BaseModel):
    brief: str = Field(min_length=3, description="The changed brief. A new run plans from it.")


class RunRetry(BaseModel):
    from_failed_step: bool = Field(
        default=False,
        description="Reuse the steps that finished and start at the one that did not (run_completed.continue_from).",
    )


class AnalysisCreated(Analysis):
    run: Run  # the first run, already started


class AnalysisDetail(Analysis):
    runs: list[Run]  # oldest first
    dashboards: list[DashboardRef] = Field(description="The dashboards that show a result of it.")


class AnalysisList(BaseModel):
    items: list[AnalysisSummary]
    limit: int
    offset: int


class MessageCreate(BaseModel):
    text: str = Field(
        min_length=1,
        description="A question about the analysis, in any language.",
        examples=["How did you calculate the average check?"],
    )
    run_id: UUID | None = Field(
        default=None, description="The run whose tab is open on screen: what \"this chart\" refers to."
    )
    edit_of: int | None = Field(
        default=None, description="The id of your newest question, when this text replaces it."
    )


class MessageRetry(BaseModel):
    run_id: UUID | None = Field(default=None, description="The run whose tab is open on screen, as in MessageCreate.")


class MessageList(BaseModel):
    items: list[AnalysisMessage]  # oldest first


class DatasetSummary(BaseModel):
    id: str
    name: str
    description: str
    domain: str
    currency: str | None
    sample_questions: list[str]


class DatasetList(BaseModel):
    default: str | None
    items: list[DatasetSummary]


class PersonalDataList(BaseModel):
    items: list[DatasetPersonalData]


class DashboardList(BaseModel):
    items: list[DashboardSummary]  # the last changed first


class DashboardResult(BaseModel):
    """A result of a finished run: one of its charts, or one of its numbers."""

    run_id: UUID
    chart: ChartSpec | None = Field(default=None, description="The chart as the report shows it.")
    metric: str | None = Field(default=None, min_length=1, description="The name of a number of the analysis.",
                               examples=["q1_late_rate_latest"])

    @model_validator(mode="after")
    def _one_result(self):
        if (self.chart is None) == (self.metric is None):
            raise ValueError("Give either a chart or a metric.")
        return self


class DashboardCardCreate(DashboardResult):
    """A result to put on a dashboard."""

    period: PeriodMode | None = Field(
        default=None, description="rolling: keep it up to date; fixed: keep it as it is. Empty: code decides "
                                  "(POST /dashboards/period says how).")


class DashboardInsights(BaseModel):
    dashboard: DashboardView
    error: str | None = Field(description="Why nothing was written, for the user. The numbers are not affected.")


class DashboardCreate(BaseModel):
    title: str = Field(min_length=1, max_length=TITLE_LENGTH, examples=["Branch sales"])
    card: DashboardCardCreate | None = Field(default=None, description="Its first card. Empty: an empty dashboard.")


class DashboardPlanCreate(BaseModel):
    brief: str = Field(min_length=1, description="What the dashboard should show, in any language.",
                       examples=["Sales of the branches, the best selling dishes and the average check"])
    name_it: bool = Field(default=False, description="The agent gives the dashboard a name too.")


class DashboardPlanAccept(BaseModel):
    items: list[int] = Field(min_length=1, max_length=50, description="The ids of the items you want.")


class DashboardUpdate(BaseModel):
    """A save of the Edit mode. What is left out stays; the save is stored as a whole or not at all."""

    title: str | None = Field(default=None, min_length=1, max_length=TITLE_LENGTH,
                              description="A new name for the dashboard.")
    cards: list[CardChange] = Field(default_factory=list, max_length=MAX_CARDS, description="The changed cards.")
    remove: list[UUID] = Field(default_factory=list, max_length=MAX_CARDS,
                               description="Cards to take off; their analyses stay.")


class DashboardFiltersSave(BaseModel):
    """The filters everybody sees when the dashboard opens. They replace the saved ones."""

    filters: Filters = Field(default_factory=Filters, description="Of the whole dashboard. Empty: none.")
    cards: dict[UUID, Filters] = Field(default_factory=dict, max_length=100,
                                       description="Of single cards; a card that is left out has none of its own.")


class DashboardMessageCreate(BaseModel):
    text: str = Field(min_length=1, description="A question about the dashboard, in any language.",
                      examples=["Why did the North branch sell less in October?"])
    edit_of: int | None = Field(
        default=None, description="The id of your newest question, when this text replaces it.")
    filters: ActiveFilters | None = Field(
        default=None, description="The filters that are set on the page now. Empty: the saved ones.")


class DashboardMessageRetry(BaseModel):
    filters: ActiveFilters | None = Field(default=None, description="As in a question.")


class DashboardCardAdded(BaseModel):
    id: UUID = Field(description="The new card, to take it off again.")


class ReportCharts(BaseModel):
    charts: list[ChartSpec] = Field(description="The charts the report shows now.")
    original: list[ChartSpec] = Field(description="The charts the agents made (or suggested for older runs).")
    version: int = Field(description="The saved edit shown now; 0: the report as the agents made it.")


class ReportChartsUpdate(BaseModel):
    charts: list[ChartSpec] = Field(max_length=MAX_EDIT_CHARTS, description="The charts, in their order.")
    base_version: int = Field(ge=0, description="The version the edit started from (from GET .../report/charts).")
    source: Literal["panel", "chat"] = "panel"


class RunDetail(Run):
    steps: list[RunStep]


class RunList(BaseModel):
    items: list[Run]
    limit: int
    offset: int


class CapabilityGapList(BaseModel):
    items: list[CapabilityGapRecord]
    limit: int
    offset: int


class CheckResult(BaseModel):
    status: Literal["ok", "error"]
    detail: str


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    checks: dict[str, CheckResult]


class UploadList(BaseModel):
    items: list[Upload]


class FinalReportSection(BaseModel):
    """One result of the final report: its run's report as it is now (charts: GET /runs/{id}/report/charts)."""

    run_id: UUID
    seq: int
    question: str
    status: str
    report: dict[str, Any] = Field(description="The Insight Agent's report (InsightReport).")
    analysis: dict[str, Any] | None = Field(description="The SQL results and metrics (SqlAnalysisResult).")
    plan: dict[str, Any] | None = Field(description="The approved plan (AnalysisPlan).")
    quality: dict[str, Any] | None = Field(description="The Data Quality Agent's checks (QualityReport).")


class FinalReportView(BaseModel):
    """The newest final report of an analysis: the Report Agent's text, then one section per result."""

    version: int
    created_at: dt.datetime
    source: str = Field(description="button or chat")
    model: str
    content: dict[str, Any] = Field(
        description="headline, summary, takeaways [{statement, calculations}], recommendations, next_questions, "
                    "number_check {headline, summary, takeaways}."
    )
    sections: list[FinalReportSection]
    new_results: list[UUID] = Field(description="Results that finished after this version: combine again to add them.")


# -- logins and users (app/auth) --


def _email(value: str) -> str:
    value = value.strip().lower()
    name, at, domain = value.partition("@")
    if not (name and at and "." in domain.strip(".")) or "@" in domain or any(c.isspace() for c in value):
        raise ValueError("This is not an e-mail address.")
    return value


def _person_name(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("The name is empty.")
    return value


Email = Annotated[str, Field(max_length=254), AfterValidator(_email)]
PersonName = Annotated[str, Field(max_length=80), AfterValidator(_person_name)]
NewPassword = Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)]
GivenSecret = Annotated[str, Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)]


class LoginRequest(BaseModel):
    email: Email
    password: GivenSecret


class SetupRequest(BaseModel):
    code: GivenSecret
    email: Email
    name: PersonName
    password: NewPassword


class PasswordChange(BaseModel):
    current: GivenSecret
    password: NewPassword


class LinkCheck(BaseModel):
    token: GivenSecret


class LinkAccept(LinkCheck):
    password: NewPassword


class LinkedPerson(BaseModel):
    name: str
    email: str
    invited: bool  # false: they have a password and choose a new one


class SessionInfo(BaseModel):
    user: User | None
    can_view: bool  # false: only the login page
    can_work: bool  # ask, approve, upload, build
    can_manage: bool  # the users
    login: bool  # false: the server runs without logins (ACCESS_MODE=open)
    setup: SetupState


class UserCreate(BaseModel):
    email: Email
    name: PersonName
    role: Role
    team_id: UUID = FIRST_TEAM


class UserUpdate(BaseModel):
    name: PersonName | None = None
    role: Role | None = None
    active: bool | None = None
    team_id: UUID | None = None


class UserList(BaseModel):
    items: list[User]


class DatasetName(BaseModel):
    id: str
    name: str


class TeamInput(BaseModel):
    name: PersonName
    datasets: list[str] | None = Field(description="Ids of the data sources it may use; null: all, later ones too.")


class TeamList(BaseModel):
    items: list[Team]
    datasets: list[DatasetName] = Field(description="Every data source of this server.")
