"""Request and response bodies of the API (the stored records live in app/history/models.py)."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.history import Analysis, AnalysisMessage, AnalysisSummary, CapabilityGapRecord, Run, RunStep, Upload
from app.models.agent_outputs import ChartSpec
from app.reports import MAX_EDIT_CHARTS


class RunCreate(BaseModel):
    question: str = Field(
        min_length=3,
        description="The analytical question in natural language.",
        examples=["Why did Khatai branch sales drop in October 2026?"],
    )
    model: str | None = Field(default=None, description="LLM model for this run. Empty = the default model.")
    dataset: str | None = Field(
        default=None, description="Dataset to analyse (GET /datasets). Empty = the default dataset.",
        examples=["restaurant"],
    )


class AnalysisCreate(BaseModel):
    brief: str = Field(
        min_length=3,
        description="What to analyse: a question, or a few sentences of requirements.",
        examples=["Why did Khatai branch sales drop in October 2026? Compare with the other branches."],
    )
    model: str | None = Field(default=None, description="LLM model for its runs. Empty = the default model.")
    dataset: str | None = Field(
        default=None, description="Dataset to analyse (GET /datasets). Empty = the default dataset.",
        examples=["restaurant"],
    )


class AnalysisCreated(Analysis):
    run: Run  # the first run, already started


class AnalysisDetail(Analysis):
    runs: list[Run]  # oldest first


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
    default: str
    items: list[DatasetSummary]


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
