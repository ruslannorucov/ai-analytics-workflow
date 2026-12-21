"""AgentContext: the tools of one run, handed to every agent by LangGraph.

LangGraph keeps two kinds of data apart:
- state (WorkflowState): what the agents produce. It is saved by the checkpointer
  after every node, so a paused run can continue later. It must be plain data.
- context (this class): live objects such as the LLM client and database
  connections. It is passed again on every invoke/resume and never saved.
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

from app.datasets import DatasetTemplate
from app.datasource import DataSource
from app.llm import StructuredLlm


class ActivityLog(Protocol):
    """Where agents report what they are doing (becomes `log` events in the UI)."""

    def log(self, node_id: str, message: str, level: Literal["info", "warning"] = "info", **data: Any) -> None: ...


class _NoLog:
    def log(self, node_id, message, level="info", **data) -> None:
        pass


@dataclass
class AgentContext:
    run_id: UUID
    llm: StructuredLlm
    data_source: DataSource  # the run's dataset: read-only, its own schema and allowlist
    activity: ActivityLog = _NoLog()
    #: Business knowledge about the run's dataset (rules, metrics, examples). None = the views only.
    dataset: DatasetTemplate | None = None
    #: Pause for a person to approve the plan before any SQL is written (the run's brief).
    plan_approval: bool = False
    plan_max_attempts: int = 3
    sql_approval_mode: Literal["always"] = "always"
    sql_max_attempts: int = 3

    def log(self, node_id: str, message: str, level: Literal["info", "warning"] = "info", **data: Any) -> None:
        self.activity.log(node_id, message, level, **data)
