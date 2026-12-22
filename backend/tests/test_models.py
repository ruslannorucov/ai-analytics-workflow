"""Unit tests (no database): statuses, structured agent outputs, workflow definition."""

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.datasource import QueryResult
from app.models.agent_outputs import (
    AgentStatus,
    AnalysisPlan,
    InsightOutput,
    InsightReport,
    NextAction,
    OrchestratorOutput,
    QueryOutput,
    SqlAnalysisOutput,
    SqlAnalysisResult,
    to_json_scalar,
)
from app.models.enums import NodeId, RunStatus, StepStatus
from app.workflow import WORKFLOW

MIGRATION = Path(__file__).resolve().parents[1] / "db" / "migrations" / "003_app_schema.sql"

PLAN = {
    "objective": "Find why late deliveries rose in the last three months of data.",
    "steps": [
        {"step_id": 1, "agent": "sql_analysis", "task": "Monthly late delivery rate."},
        {"step_id": 2, "agent": "insight", "task": "Explain the change.", "depends_on": [1]},
    ],
    "assumptions": ["The last three months are the last three full months in the dataset."],
}


def _check_values(table: str) -> set[str]:
    """The allowed statuses: from the newest migration that replaced the check, or from 003."""
    for path in sorted(MIGRATION.parent.glob("*.sql"), reverse=True):
        changed = re.search(rf"ADD CONSTRAINT {table}_status_check CHECK \(status IN \((.*?)\)\)", path.read_text(), re.S)
        if changed:
            return set(re.findall(r"'(\w+)'", changed.group(1)))
    sql = MIGRATION.read_text()
    block = re.search(rf"CREATE TABLE app\.{table} \((.*?)\n\);", sql, re.S).group(1)
    check = re.search(r"status IN \((.*?)\)\)", block, re.S).group(1)
    return set(re.findall(r"'(\w+)'", check))


# -- statuses ----------------------------------------------------------------------

def test_run_statuses_match_database():
    assert {s.value for s in RunStatus} == _check_values("runs")


def test_step_statuses_match_database():
    assert {s.value for s in StepStatus} == _check_values("run_steps")


# -- agent outputs -------------------------------------------------------------------

def test_orchestrator_output_from_json():
    output = OrchestratorOutput.model_validate({
        "status": "completed", "summary": "Plan with 2 steps.", "next_action": "continue", "payload": PLAN,
    })
    assert output.agent is NodeId.ORCHESTRATOR
    assert output.payload.steps[1].agent is NodeId.INSIGHT
    assert output.payload.steps[1].depends_on == [1]


def test_status_must_be_known_value():
    with pytest.raises(ValidationError):
        OrchestratorOutput(status="done", summary="x", next_action="continue", payload=PLAN)


def test_completed_result_needs_payload():
    with pytest.raises(ValidationError, match="must carry a payload"):
        OrchestratorOutput(status=AgentStatus.COMPLETED, summary="x", next_action=NextAction.CONTINUE)


def test_failed_result_needs_error_and_cannot_continue():
    with pytest.raises(ValidationError, match="must explain the error"):
        SqlAnalysisOutput(status="failed", summary="x", next_action="stop")
    with pytest.raises(ValidationError, match="cannot continue"):
        SqlAnalysisOutput(status="failed", summary="x", next_action="continue", error="timeout")
    failed = SqlAnalysisOutput(status="failed", summary="Query timed out.", next_action="retry", error="timeout")
    assert failed.payload is None


def test_agent_name_is_fixed_per_output_type():
    with pytest.raises(ValidationError):
        InsightOutput(agent="orchestrator", status="failed", summary="x", next_action="stop", error="e")


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        AnalysisPlan.model_validate({**PLAN, "priority": "high"})


def test_plan_steps_must_depend_on_earlier_steps():
    bad = {**PLAN, "steps": [{"step_id": 1, "agent": "sql_analysis", "task": "x", "depends_on": [2]}]}
    with pytest.raises(ValidationError, match="do not come before it"):
        AnalysisPlan.model_validate(bad)


def test_plan_needs_a_data_step():
    only_insight = {**PLAN, "steps": [{"step_id": 1, "agent": "insight", "task": "Explain."}]}
    with pytest.raises(ValidationError, match="at least one sql_analysis step"):
        AnalysisPlan.model_validate(only_insight)
    duplicate = {**PLAN, "steps": [PLAN["steps"][0], PLAN["steps"][0]]}
    with pytest.raises(ValidationError, match="duplicate step_id"):
        AnalysisPlan.model_validate(duplicate)


def test_orchestrator_cannot_assign_work_to_itself():
    bad = {**PLAN, "steps": [{"step_id": 1, "agent": "orchestrator", "task": "x"}]}
    with pytest.raises(ValidationError):
        AnalysisPlan.model_validate(bad)


def test_insight_report_separates_findings_and_hypotheses():
    report = InsightReport.model_validate({
        "headline": "Late deliveries doubled in March 2018.",
        "answer": "The late delivery rate rose from 8% to 16%.",
        "verified_findings": [{"statement": "Late rate rose to 16%.", "evidence": ["late_rate_2018_03"]}],
        "hypotheses": [{
            "statement": "Carnival season slowed carriers.",
            "rationale": "The rise starts in February.",
            "how_to_verify": "Compare carrier handover times by week.",
            "confidence": "low",
        }],
    })
    assert report.hypotheses[0].confidence == "low"
    with pytest.raises(ValidationError):  # a finding needs evidence
        InsightReport.model_validate({**report.model_dump(), "verified_findings": [{"statement": "x", "evidence": []}]})
    assert report.follow_up_questions == []  # optional: older runs have none
    with pytest.raises(ValidationError):  # at most 3 suggestions for the chat
        InsightReport.model_validate({**report.model_dump(), "follow_up_questions": ["a?", "b?", "c?", "d?"]})


def test_query_output_summarises_rows_as_json_values():
    result = QueryResult(
        sql="SELECT ...",
        columns=["month", "late_pct", "orders"],
        rows=[(dt.date(2018, m, 1), Decimal("12.5"), 100 + m) for m in range(1, 13)],
        duration_ms=7,
        row_limit=1000,
        hit_row_limit=False,
    )
    output = QueryOutput.from_query_result("Monthly late rate", result, sample_size=3)
    assert output.row_count == 12
    assert output.sample_rows == [
        {"month": "2018-01-01", "late_pct": 12.5, "orders": 101},
        {"month": "2018-02-01", "late_pct": 12.5, "orders": 102},
        {"month": "2018-03-01", "late_pct": 12.5, "orders": 103},
    ]
    analysis = SqlAnalysisResult(queries=[output])
    assert analysis.model_dump(mode="json")["queries"][0]["sample_rows"][0]["late_pct"] == 12.5


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, True),
        (Decimal("1.50"), 1.5),
        (float("nan"), None),
        (dt.datetime(2018, 3, 1, 12, 30), "2018-03-01T12:30:00"),
        (dt.timedelta(days=1), 86400.0),
        (UUID("12345678-1234-5678-1234-567812345678"), "12345678-1234-5678-1234-567812345678"),
        (b"\x00\x01", "<2 bytes>"),
    ],
)
def test_to_json_scalar(value, expected):
    assert to_json_scalar(value) == expected


def test_llm_facing_models_have_json_schemas():
    """with_structured_output (Phase 4) sends these schemas to the LLM."""
    for model in (AnalysisPlan, InsightReport):
        schema = model.model_json_schema()
        assert schema["additionalProperties"] is False
        assert all("description" in field or "$ref" in field for field in schema["properties"].values())


# -- workflow definition --------------------------------------------------------------

def test_workflow_has_one_node_per_agent():
    assert [node.id for node in WORKFLOW.nodes] == list(NodeId)
    assert WORKFLOW.entry_node is NodeId.EXCEL
    assert WORKFLOW.start_nodes == [NodeId.EXCEL, NodeId.ORCHESTRATOR]


def test_workflow_edges_connect_known_nodes_in_order():
    node_ids = [node.id for node in WORKFLOW.nodes]
    for edge in WORKFLOW.edges:
        assert node_ids.index(edge.source) < node_ids.index(edge.target)
    assert len({edge.id for edge in WORKFLOW.edges}) == len(WORKFLOW.edges)


def test_workflow_output_models_exist():
    import app.models.agent_outputs as outputs

    for node in WORKFLOW.nodes:
        assert hasattr(outputs, node.output_model)
