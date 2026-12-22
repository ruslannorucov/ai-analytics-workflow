"""What the Analyst Chat Agent knows about an analysis: built from the run history only.

A calculation is one finished run of the analysis with the outputs of its agents
(plan, SQL results and metrics, data quality, report). The agent gets them as
text; the number check gets the metrics and query rows.
"""

from dataclasses import dataclass, field

from pydantic import ValidationError

from app.agents.charts import charts_for, is_numeric
from app.history import Analysis, Run, RunRepository, RunStep
from app.models.agent_outputs import (
    AnalysisPlan,
    ChartSpec,
    DataQualityOutput,
    InsightOutput,
    InsightReport,
    Metric,
    OrchestratorOutput,
    QualityReport,
    QueryOutput,
    SqlAnalysisOutput,
    SqlAnalysisResult,
)
from app.models.enums import FINAL_RUN_STATUSES, NodeId

SAMPLE_ROWS = 10  # rows per query shown to the agent (the run stores at most 10)


@dataclass
class Calculation:
    run: Run
    plan: AnalysisPlan | None = None
    result: SqlAnalysisResult | None = None
    quality: QualityReport | None = None
    report: InsightReport | None = None
    charts: list[ChartSpec] = field(default_factory=list)  # what its report shows now (with edits)
    edit_version: int = 0  # the saved chart edit shown now (0: none)


def load_calculations(repository: RunRepository, runs: list[Run]) -> list[Calculation]:
    """The finished runs of an analysis with their agents' outputs, oldest first."""
    calculations = []
    for run in runs:
        if run.status not in FINAL_RUN_STATUSES:
            continue
        latest = _latest_outputs(repository.list_steps(run.id))
        calc = Calculation(run=run)
        calc.plan = _payload(OrchestratorOutput, latest.get(NodeId.ORCHESTRATOR))
        calc.result = _payload(SqlAnalysisOutput, latest.get(NodeId.SQL_ANALYSIS))
        calc.quality = _payload(DataQualityOutput, latest.get(NodeId.DATA_QUALITY))
        calc.report = _payload(InsightOutput, latest.get(NodeId.INSIGHT))
        if calc.report is not None and calc.result is not None:
            edit = repository.latest_report_edit(run.id)
            if edit is not None:
                calc.charts, calc.edit_version = [ChartSpec.model_validate(c) for c in edit.charts], edit.version
            else:
                calc.charts = _recorded_charts(latest.get(NodeId.INSIGHT)) or charts_for(
                    calc.report.charts, calc.result.queries,
                    [item for finding in calc.report.verified_findings for item in finding.evidence],
                )
        calculations.append(calc)
    return calculations


def evidence(calculations: list[Calculation]) -> tuple[list[Metric], list[QueryOutput]]:
    """Every metric and query result of the analysis (for the number check)."""
    metrics = [m for c in calculations if c.result for m in c.result.metrics]
    queries = [q for c in calculations if c.result for q in c.result.queries]
    return metrics, queries


def context_text(analysis: Analysis, calculations: list[Calculation], dataset_name: str,
                 data_notes: list[str] | None = None, open_seq: int | None = None) -> str:
    """The analysis as the agent reads it.

    data_notes: what to know about the data (e.g. masked columns). open_seq: the
    calculation the user has open on screen (its tab), when the browser said so.
    """
    parts = [f"Analysis brief: {analysis.brief}", f"Dataset: {dataset_name}"]
    if open_seq is not None:
        parts.append(f"The user has calculation {open_seq} open on screen.")
    if data_notes:
        parts.append("Data notes:\n" + "\n".join(f"- {note}" for note in data_notes))
    if not calculations:
        parts.append("No calculation has finished yet.")
    for calc in calculations:
        parts.append(_calculation_text(calc))
    return "\n\n".join(parts)


def _calculation_text(calc: Calculation) -> str:
    run = calc.run
    origin = "the brief" if run.trigger == "initial" else f"a chat question ({run.trigger})"
    lines = [f"## Calculation {run.seq} (from {origin}), status {run.status.value}", f"Task: {run.question}"]
    if run.error:
        lines.append(f"Ended with: {run.error}")
    if calc.plan:
        lines.append(f"Plan objective: {calc.plan.objective}")
        lines += [f"- step {s.step_id} ({s.agent}): {s.task}" for s in calc.plan.steps]
        if calc.plan.assumptions:
            lines.append("Assumptions: " + "; ".join(calc.plan.assumptions))
    if calc.result:
        for number, query in enumerate(calc.result.queries, start=1):
            lines.append(f"Query {number}: {query.purpose} ({query.row_count} rows"
                         f"{', cut at the row limit' if query.hit_row_limit else ''})")
            lines.append(f"SQL: {query.sql}")
            kinds = [f"{c} ({'number' if is_numeric(query, c) else 'text'})" for c in query.columns]
            lines.append(f"Columns: {', '.join(kinds)}")
            for row in query.sample_rows[:SAMPLE_ROWS]:
                lines.append(f"  row: {row}")
        if calc.result.metrics:
            lines.append("Metrics (computed by code):")
            lines += [f"- {m.name} = {m.value}{f' {m.unit}' if m.unit else ''}"
                      f"{f' ({m.description})' if m.description else ''}" for m in calc.result.metrics]
    if calc.quality and calc.quality.problems:
        lines.append("Data quality problems:")
        lines += [f"- {c.status}: {c.detail}" for c in calc.quality.problems]
    if calc.report:
        report = calc.report
        lines.append(f"Answer given: {report.headline}\n{report.answer}")
        lines += [f"- verified: {f.statement} [evidence: {', '.join(f.evidence)}]" for f in report.verified_findings]
        lines += [f"- hypothesis: {h.statement} (verify: {h.how_to_verify})" for h in report.hypotheses]
        lines += [f"- limitation: {item}" for item in report.limitations]
    if calc.charts:
        edited = f" (edited, version {calc.edit_version})" if calc.edit_version else ""
        lines.append(f"Charts of its report now{edited}:")
        lines += [f"- Figure {n}: {chart.model_dump_json()}" for n, chart in enumerate(calc.charts, start=1)]
    elif calc.report:
        lines.append("Its report has no charts now.")
    return "\n".join(lines)


def _recorded_charts(output: dict | None) -> list[ChartSpec]:
    try:
        return InsightOutput.model_validate(output).charts if output else []
    except ValidationError:
        return []


def _latest_outputs(steps: list[RunStep]) -> dict[str, dict]:
    """The output of each node's last step (a node that ran again has several)."""
    latest: dict[str, dict] = {}
    for step in steps:
        if step.output is not None:
            latest[step.node_id] = step.output
    return latest


def _payload(model, output: dict | None):
    if output is None:
        return None
    try:
        return model.model_validate(output).payload
    except ValidationError:  # an output written by an older version: the chat simply does without it
        return None
