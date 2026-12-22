"""Statuses and identifiers shared by the API, the run history and (Phase 4) the agents.

The values must match the CHECK constraints of app.runs and app.run_steps in
db/migrations/ (003_app_schema.sql, 017_cancelled_steps.sql); tests/test_models.py checks that they do.
"""

from enum import StrEnum


class NodeId(StrEnum):
    """Workflow nodes. Each one is an agent in Phase 4 and a node in the React Flow UI."""

    EXCEL = "excel"  # first only when the analysis reads an uploaded file
    ORCHESTRATOR = "orchestrator"
    SQL_ANALYSIS = "sql_analysis"
    DATA_QUALITY = "data_quality"
    INSIGHT = "insight"


class RunStatus(StrEnum):
    PENDING = "pending"  # recorded, not started yet
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"  # paused until a human approves the SQL
    NEEDS_REVIEW = "needs_review"  # finished, but a human should check the result
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"  # a human rejected the SQL and the run ended
    CANCELLED = "cancelled"  # a person stopped the run


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    NEEDS_REVIEW = "needs_review"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"  # a person stopped the run during this step


#: A run in one of these states will not change any more.
FINAL_RUN_STATUSES = frozenset({
    RunStatus.NEEDS_REVIEW, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.REJECTED, RunStatus.CANCELLED,
})

#: A step in one of these states has ended.
FINAL_STEP_STATUSES = frozenset({
    StepStatus.NEEDS_REVIEW, StepStatus.COMPLETED, StepStatus.FAILED, StepStatus.REJECTED, StepStatus.SKIPPED,
    StepStatus.CANCELLED,
})
