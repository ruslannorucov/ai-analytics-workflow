"""What goes into a run's report, read from the run history.

The report is built only from what the agents actually recorded (app.run_steps
outputs), never from new LLM calls: downloading a report costs no tokens and
always matches what the interface showed for the same run.
"""

import datetime as dt
import logging
from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError

from app.agents.charts import charts_for
from app.history import ReportEdit, Run, RunStep
from app.models.agent_outputs import (
    AnalysisPlan,
    CapabilityGap,
    ChartSpec,
    DataQualityOutput,
    InsightOutput,
    InsightReport,
    Metric,
    OrchestratorOutput,
    QualityReport,
    SqlAnalysisOutput,
    SqlAnalysisResult,
)
from app.models.enums import NodeId, RunStatus, StepStatus

logger = logging.getLogger(__name__)

# A node's output counts when the node produced a result: completed, or completed with a warning.
_RESULT_STATUSES = frozenset({StepStatus.COMPLETED, StepStatus.NEEDS_REVIEW})


class ReportNotAvailableError(Exception):
    """The run has no Insight Agent report (still running, or it ended before the Insight Agent)."""


@dataclass(frozen=True)
class ReportContent:
    run_id: UUID
    question: str
    model: str
    status: RunStatus
    created_at: dt.datetime
    finished_at: dt.datetime | None
    duration_ms: int | None
    total_tokens: int
    insight: InsightReport
    review_note: str | None  # the Insight Agent's warning, shown when the run needs review
    plan: AnalysisPlan | None
    analysis: SqlAnalysisResult | None
    charts: list[ChartSpec]  # what the report shows: the newest edit, else the agents' charts
    original_charts: list[ChartSpec]  # the agents' charts (or our suggestion for older runs)
    edit_version: int  # 0: as the agents made it
    quality: QualityReport | None
    dataset_name: str
    gaps: list[CapabilityGap]  # parts of the question the platform could not do

    @property
    def key_metrics(self) -> list[Metric]:
        return key_metrics(self.insight, self.analysis)


@dataclass(frozen=True)
class FinalSection:
    """One result of a final report: its number, its tab name and its report as it is now."""

    seq: int
    label: str
    content: ReportContent


@dataclass(frozen=True)
class FinalReportContent:
    """What goes into a final report's exports: the Report Agent's text and each result's report."""

    analysis_id: UUID
    brief: str
    dataset_name: str
    version: int
    created_at: dt.datetime
    model: str
    headline: str
    summary: str
    takeaways: list[tuple[str, list[int]]]  # statement, the result numbers it rests on
    recommendations: list[str]
    next_questions: list[str]
    unmatched: list[str]  # numbers of the Report Agent's text that our code found nowhere in the results
    sections: list[FinalSection]


def build_report_content(
    run: Run, steps: list[RunStep], dataset_name: str | None = None, edit: ReportEdit | None = None
) -> ReportContent:
    """Collect the latest result of each agent. Raises ReportNotAvailableError without an insight.

    Charts: the newest edit when there is one (app/reports/edits.py checked it before it
    was stored), else the ones the run recorded; a run from before charts gets our code's
    suggestion, drawn from its stored sample rows.
    """
    insight_step = _latest_result(steps, NodeId.INSIGHT)
    if insight_step is None:
        raise ReportNotAvailableError(
            "This run has no report: it is still working or it ended before the Insight Agent."
        )
    try:
        insight = InsightOutput.model_validate(insight_step.output)
        plan_step = _latest_result(steps, NodeId.ORCHESTRATOR)
        orchestrator = OrchestratorOutput.model_validate(plan_step.output) if plan_step else None
        plan = orchestrator.payload if orchestrator else None
        analysis_step = _latest_result(steps, NodeId.SQL_ANALYSIS)
        analysis = SqlAnalysisOutput.model_validate(analysis_step.output).payload if analysis_step else None
        quality_step = _latest_result(steps, NodeId.DATA_QUALITY)
        quality = DataQualityOutput.model_validate(quality_step.output).payload if quality_step else None
    except ValidationError:
        logger.warning("Run %s: stored results do not validate as a report", run.id, exc_info=True)
        raise ReportNotAvailableError("The stored results of this run cannot be read as a report.") from None
    if insight.payload is None:
        raise ReportNotAvailableError("The Insight Agent recorded no report for this run.")
    original = (insight.charts or _charts(insight.payload, analysis)) if analysis else []
    edited = [ChartSpec.model_validate(chart) for chart in edit.charts] if edit else None

    return ReportContent(
        run_id=run.id,
        question=run.question,
        model=run.model,
        status=run.status,
        created_at=run.created_at,
        finished_at=run.finished_at,
        duration_ms=run.duration_ms,
        total_tokens=run.total_tokens,
        insight=insight.payload,
        review_note=insight.error or insight_step.error,
        plan=plan,
        analysis=analysis,
        charts=original if edited is None else edited,
        original_charts=original,
        edit_version=edit.version if edit else 0,
        quality=quality,
        dataset_name=dataset_name or run.dataset,
        gaps=orchestrator.capability_gaps if orchestrator else [],
    )


def _charts(report: InsightReport, analysis: SqlAnalysisResult) -> list[ChartSpec]:
    evidence = [item for finding in report.verified_findings for item in finding.evidence]
    return charts_for(report.charts, analysis.queries, evidence)


def _latest_result(steps: list[RunStep], node_id: NodeId) -> RunStep | None:
    """The last attempt of a node that produced a result (a rejected SQL attempt is skipped)."""
    candidates = [s for s in steps if s.node_id == node_id and s.status in _RESULT_STATUSES and s.output]
    return max(candidates, key=lambda s: s.attempt, default=None)


def key_metrics(insight: InsightReport, analysis: SqlAnalysisResult | None, limit: int = 4) -> list[Metric]:
    """Metrics that verified findings cite as evidence: the numbers behind the answer.

    The same rule as keyMetrics() in the interface (frontend/src/state/runState.js),
    so the PDF shows the same key numbers as the Report tab.
    """
    if analysis is None:
        return []
    by_name = {m.name.lower(): m for m in analysis.metrics}
    cited: list[Metric] = []
    for finding in insight.verified_findings:
        for item in finding.evidence:
            metric = by_name.get(item.strip().lower())
            if metric is not None and metric not in cited:
                cited.append(metric)
    return cited[:limit]
