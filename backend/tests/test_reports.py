"""Report PDF: built from recorded agent outputs only (no database or LLM needed here)."""

import datetime as dt
import re
import uuid

import pytest

from app.history import Run, RunStep
from app.models.agent_outputs import (
    AnalysisPlan,
    ChartSpec,
    InsightOutput,
    InsightReport,
    OrchestratorOutput,
    QueryOutput,
    SqlAnalysisOutput,
    SqlAnalysisResult,
)
from app.models.enums import RunStatus, StepStatus
from app.reports import ReportNotAvailableError, build_report_content, render_report_pdf, report_filename

NOW = dt.datetime(2026, 12, 19, 18, 0, tzinfo=dt.UTC)
RUN_ID = uuid.UUID("12345678-1234-5678-1234-567812345678")

PLAN = AnalysisPlan(
    objective="Find why late deliveries rose.",
    steps=[{"step_id": 1, "agent": "sql_analysis", "task": "Monthly late delivery rate."}],
    assumptions=["The last three complete months are June to August 2018."],
    relationship_checks=[{"first_measure": "late rate", "second_measure": "review score", "across": "states"}],
)
QUERY = QueryOutput(
    purpose="Monthly late delivery rate",
    sql="SELECT\n  month,\n  late_pct\nFROM analytics.order_delivery\nLIMIT 1000",
    columns=["month", "late_pct"],
    row_count=24,
    hit_row_limit=False,
    duration_ms=120,
    sample_rows=[
        {"month": "2018-03", "late_pct": 21.4},
        {"month": "2018-04", "late_pct": None},
        {"month": "2018-05", "late_pct": 12.0},
    ],
)
ANALYSIS = SqlAnalysisResult(
    queries=[QUERY],
    metrics=[
        {"name": "q1_late_pct_max", "value": 21.4, "unit": "%", "description": "Highest monthly late rate"},
        {"name": "q1_groups", "value": 24, "unit": "rows"},
    ],
    notes=["2016 has very few orders."],
)
# Azerbaijani text and markup characters: both must reach the PDF as plain text.
REPORT = InsightReport(
    headline="Gecikmələr 2018-in əvvəlində artdı.",
    answer="Gecikmiş çatdırılma payı mart ayında ən yüksək oldu.\n\nSəbəb <b>& təxminlər</b> aşağıdadır.",
    verified_findings=[
        {"statement": "Mart ayında pik oldu.", "evidence": ["q1_late_pct_max", "Monthly late delivery rate"]}
    ],
    hypotheses=[
        {
            "statement": "Daşıyıcı tutumu az idi.",
            "rationale": "Həcm artdı.",
            "how_to_verify": "Daşıyıcı günlərini müqayisə et.",
            "confidence": "medium",
        }
    ],
    recommendations=["Daşıyıcıları yoxla."],
    limitations=["Yalnız Olist məlumatı."],
    follow_up_questions=["Hansı ştatlarda gecikmə çoxdur?"],
)


def _run(status=RunStatus.COMPLETED):
    return Run(
        id=RUN_ID,
        analysis_id=RUN_ID,
        seq=1,
        trigger="initial",
        question="Niyə gecikmələr artdı?",
        model="test-model",
        dataset="ecommerce",
        status=status,
        created_at=NOW,
        started_at=NOW,
        finished_at=NOW,
        duration_ms=48_000,
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        cost_estimate_usd=None,
        final_result=None,
        error=None,
    )


def _step(node_id, output, attempt=1, status=StepStatus.COMPLETED, step_id=1):
    return RunStep(
        id=step_id,
        run_id=RUN_ID,
        node_id=node_id,
        attempt=attempt,
        status=status,
        started_at=NOW,
        finished_at=NOW,
        duration_ms=10,
        prompt_tokens=0,
        completion_tokens=0,
        input=None,
        output=output and output.model_dump(mode="json"),
        error=None,
    )


def _steps():
    return [
        _step(
            "orchestrator",
            OrchestratorOutput(status="completed", summary="Plan.", next_action="continue", payload=PLAN),
        ),
        # A rejected first SQL attempt carries no result: the report uses attempt 2.
        _step("sql_analysis", None, attempt=1, status=StepStatus.REJECTED, step_id=2),
        _step(
            "sql_analysis",
            SqlAnalysisOutput(status="completed", summary="Ran.", next_action="continue", payload=ANALYSIS),
            attempt=2,
            step_id=3,
        ),
        _step(
            "insight", InsightOutput(status="completed", summary="Done.", next_action="stop", payload=REPORT), step_id=4
        ),
    ]


def test_content_uses_the_latest_result_of_each_agent():
    content = build_report_content(_run(), _steps())
    assert content.insight == REPORT
    assert content.plan == PLAN
    assert content.analysis == ANALYSIS
    # Only metrics that a verified finding cites, as in the Report tab.
    assert [m.name for m in content.key_metrics] == ["q1_late_pct_max"]


def test_no_report_before_the_insight_agent():
    with pytest.raises(ReportNotAvailableError, match="no report"):
        build_report_content(_run(RunStatus.FAILED), _steps()[:3])


def test_report_without_plan_or_analysis_still_renders():
    content = build_report_content(_run(), _steps()[3:])
    assert content.plan is None and content.analysis is None and content.key_metrics == []
    assert render_report_pdf(content).startswith(b"%PDF-")


@pytest.mark.parametrize("status", [RunStatus.COMPLETED, RunStatus.NEEDS_REVIEW])
def test_render_pdf(status):
    pdf = render_report_pdf(build_report_content(_run(status), _steps()), generated_at=NOW)
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    assert b"NotoSans" in pdf  # the embedded font that has the Azerbaijani letters
    # The report (with its figure), then the appendix on pages of its own.
    [pages] = re.findall(rb"/Count (\d+)", pdf)
    assert int(pages) >= 3


def test_filename():
    assert report_filename(build_report_content(_run(), _steps())) == "analytics-report-2026-12-19-12345678.pdf"


def test_charts_of_the_run_or_our_suggestion_for_older_runs():
    # This run is from before charts: the report gets our code's suggestion from the stored rows.
    [chart] = build_report_content(_run(), _steps()).charts
    assert (chart.query, chart.type, chart.x, chart.y) == ("Monthly late delivery rate", "line", "month", ["late_pct"])

    chosen = ChartSpec(query="Monthly late delivery rate", type="bar", x="month", y=["late_pct"],
                       title="March was the worst month", caption="The bar for March is the tallest.")
    steps = _steps()
    steps[3] = _step("insight", InsightOutput(status="completed", summary="Done.", next_action="stop",
                                              payload=REPORT, charts=[chosen]), step_id=4)
    content = build_report_content(_run(), steps)
    assert content.charts == [chosen]
    assert render_report_pdf(content).startswith(b"%PDF-")


def test_dataset_name_and_gaps():
    steps = _steps()
    steps[0] = _step("orchestrator", OrchestratorOutput(
        status="completed", summary="Plan.", next_action="continue", payload=PLAN,
        capability_gaps=[{"request": "A forecast for 2019", "kind": "capability", "reason": "No forecasts yet."}],
    ))
    content = build_report_content(_run(), steps, "Olist e-commerce")
    assert content.dataset_name == "Olist e-commerce"
    assert [g.request for g in content.gaps] == ["A forecast for 2019"]
    assert build_report_content(_run(), _steps()).dataset_name == "ecommerce"  # the id when no name is known


def test_an_edit_replaces_the_charts_and_keeps_the_original():
    from app.history import ReportEdit

    original = build_report_content(_run(), _steps()).charts
    edited = ChartSpec(query="Monthly late delivery rate", type="bar", x="month", y=["late_pct"], title="Edited")
    edit = ReportEdit(run_id=RUN_ID, version=3, charts=[edited.model_dump()], source="panel", created_at=NOW)
    content = build_report_content(_run(), _steps(), edit=edit)
    assert content.charts == [edited] and content.original_charts == original and content.edit_version == 3
    assert render_report_pdf(content).startswith(b"%PDF-")
