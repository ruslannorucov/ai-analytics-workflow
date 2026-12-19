"""Request and response bodies of the API (the stored records live in app/history/models.py)."""

from typing import Literal

from pydantic import BaseModel, Field

from app.history import Run, RunStep


class RunCreate(BaseModel):
    question: str = Field(
        min_length=3,
        description="The analytical question in natural language.",
        examples=["Analyze why customer delivery delays increased during the last three months."],
    )
    model: str | None = Field(default=None, description="LLM model for this run. Empty = the default model.")


class RunDetail(Run):
    steps: list[RunStep]


class RunList(BaseModel):
    items: list[Run]
    limit: int
    offset: int


class CheckResult(BaseModel):
    status: Literal["ok", "error"]
    detail: str


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    checks: dict[str, CheckResult]
