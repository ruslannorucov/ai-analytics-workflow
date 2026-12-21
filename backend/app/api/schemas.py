"""Request and response bodies of the API (the stored records live in app/history/models.py)."""

from typing import Literal

from pydantic import BaseModel, Field

from app.history import Analysis, AnalysisMessage, AnalysisSummary, CapabilityGapRecord, Run, RunStep, Upload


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
