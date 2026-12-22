"""WorkflowState: the shared memory of one run, saved by the checkpointer after every node.

Each agent reads what earlier agents wrote and adds its own AgentResult under its
node id. Only small, validated data lives here (no DataFrames, no connections),
because the checkpointer serialises it and the UI shows it.
"""

from typing import Any, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from app.models import agent_outputs
from app.models.agent_outputs import (
    DataQualityOutput,
    ExcelOutput,
    InsightOutput,
    OrchestratorOutput,
    SqlAnalysisOutput,
)
from app.models.enums import NodeId


class ColumnPair(BaseModel):
    """Two numeric result columns whose correlation the plan asks for."""

    model_config = ConfigDict(extra="forbid")

    first: str = Field(min_length=1, description="A numeric column of this query's result.")
    second: str = Field(min_length=1, description="Another numeric column of this query's result.")


class ProposedQuery(BaseModel):
    """One query written by the LLM (before the SQL guard)."""

    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(min_length=1, max_length=200, description="What this query answers, in one short sentence.")
    sql: str = Field(min_length=1, description="One SELECT statement over the approved views, in the SQL of the database.")
    correlate: list[ColumnPair] = Field(
        default_factory=list,
        description="Result column pairs that answer a relationship check of the plan. Empty when the plan "
                    "has none or this query does not answer one.",
    )


class SqlProposal(BaseModel):
    """The LLM's answer to the SQL step: a few queries and why they answer the plan."""

    model_config = ConfigDict(extra="forbid")

    approach: str = Field(min_length=1, max_length=600, description="How these queries answer the plan, briefly.")
    queries: list[ProposedQuery] = Field(min_length=1, max_length=4, description="One to four queries.")


class CheckedQuery(BaseModel):
    """A proposed query after the SQL guard: what the reviewer sees and what will run."""

    purpose: str
    original_sql: str
    sql: str  # the guarded SQL (re-printed, LIMIT added): exactly what runs after approval
    tables: list[str]
    row_limit: int
    correlate: list[ColumnPair] = Field(default_factory=list)  # pairs Pandas correlates after the run


class ApprovalDecision(BaseModel):
    """A human's answer to an approval request: the plan (Orchestrator) or the SQL (SQL agent).

    approved=False with feedback: the agent writes a new plan or new SQL using the feedback.
    approved=False without feedback: the run ends as rejected.
    """

    model_config = ConfigDict(extra="forbid")

    approved: bool
    feedback: str | None = Field(default=None, max_length=1000)


class WorkflowState(TypedDict, total=False):
    # input
    question: str
    dataset: str  # id of the dataset template; ctx.dataset holds the template itself
    file: bool  # the dataset is an uploaded file: the run starts with the Excel Agent
    # agent results, one key per workflow node (NodeId values)
    excel: ExcelOutput
    orchestrator: OrchestratorOutput
    sql_analysis: SqlAnalysisOutput
    data_quality: DataQualityOutput
    insight: InsightOutput
    # the agents of this run in order, from the plan (orchestrator first); others are skipped
    route: list[str]
    # every row of each SQL result, for the Data Quality Agent (checkpointed, not shown in events)
    query_rows: list[list[dict[str, Any]]]
    # Orchestrator working memory (plan approval)
    plan_attempt: int  # how many times the plan was written in this run
    plan_feedback: str | None  # the reviewer's requested changes for the next plan
    plan_rejected: bool  # a reviewer rejected the plan and the run ends
    # SQL agent working memory
    sql_attempt: int  # how many times SQL was written in this run
    sql_approach: str
    sql_queries: list[CheckedQuery]  # the current candidate queries, all passed the guard
    sql_feedback: str | None  # guard error, reviewer feedback or database error for the next attempt
    sql_rejected: bool  # a reviewer rejected the SQL and the run ends


#: Classes the checkpointer may rebuild when it loads a saved state. Anything else
#: in a checkpoint is refused: loading a checkpoint never creates arbitrary objects.
CHECKPOINT_TYPES: list[tuple[str, str]] = [
    (cls.__module__, cls.__name__)
    for cls in (
        NodeId,
        ExcelOutput, agent_outputs.FileProfile, agent_outputs.FileTable, agent_outputs.MaskedField,
        agent_outputs.AgentStatus, agent_outputs.NextAction, agent_outputs.Confidence,
        OrchestratorOutput, agent_outputs.AnalysisPlan, agent_outputs.PlanStep,
        agent_outputs.RelationshipCheck, agent_outputs.CapabilityGap,
        DataQualityOutput, agent_outputs.QualityReport, agent_outputs.QualityCheck,
        SqlAnalysisOutput, agent_outputs.SqlAnalysisResult, agent_outputs.QueryOutput, agent_outputs.Metric,
        InsightOutput, agent_outputs.InsightReport, agent_outputs.VerifiedFinding, agent_outputs.Hypothesis,
        agent_outputs.FindingCheck, agent_outputs.ChartSpec,
        CheckedQuery, ColumnPair,
    )
]


def dump(value: Any) -> Any:
    """JSON-ready form of a state value, for step inputs and events."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [dump(item) for item in value]
    return value
