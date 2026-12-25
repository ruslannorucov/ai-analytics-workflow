"""Insight Agent: turns query results and metrics into a business answer.

Input:  the question, the plan's objective and assumptions, and SqlAnalysisResult
        (queries with sample rows, Pandas metrics, data notes). No database access.
Output: InsightOutput with an InsightReport.

Verified findings vs hypotheses: a verified finding must cite evidence, and every
evidence item must be the exact name of a metric or the purpose of a query from
the analysis. Our code checks this after the LLM answers. A finding with
evidence that does not exist puts the result in needs_review, so a human checks
it before anybody trusts it.

The numbers are checked the same way (number_check.py): every number in a
verified finding should be in the evidence it cites (rounded, or as a difference
or percent change of two evidence numbers). The result of that check is part of
the output (finding_checks). A number found nowhere in the analysis puts the
result in needs_review; one from another metric or row of the analysis is only
noted (the citation is incomplete, the number is real).
"""

import json

from langchain_core.runnables import RunnableConfig

from app.models.agent_outputs import AgentStatus, InsightOutput, InsightReport, NextAction
from app.models.enums import NodeId

from . import charts as chart_rules
from . import number_check
from .base import Agent
from .context import AgentContext
from .language import ANSWER_IN_QUESTION_LANGUAGE
from .state import WorkflowState

NODE = NodeId.INSIGHT

SYSTEM_PROMPT = """\
You are the Insight Agent of an AI analytics platform. You explain analysis
results to business users. You never see the database; you only get the results
below.

Rules:
- verified_findings: only statements the results show directly, with the numbers.
  Each evidence item must be copied exactly from the metric names or the query
  purposes listed below. No evidence, no verified finding.
- Every number in a verified finding must come from its own evidence: a metric
  value or a value in the cited query's rows, rounded as you like, or the
  difference or percent change of two of them. Cite every metric or query a
  number comes from. Our code checks every number; put any other number in the
  answer or in a hypothesis, not in a finding.
- A relationship between two measures ("X is related to Y", "X drives Y") is a
  verified finding only when a *_corr_* metric backs it; quote its r value.
  Correlation is not causation: a cause is always a hypothesis.
  Correlations exist only for the relationship checks of the plan; when a check has
  no *_corr_* metric (too few rows, see the notes), say so in limitations.
- hypotheses: possible causes the data does not prove. Say why each is plausible,
  how to verify it, and your confidence.
- Mention data limits, e.g. incomplete months at the edge of the data or small
  row counts, in limitations.
- headline: one sentence that answers the question. answer: 2-4 short paragraphs
  in plain business language. recommendations: concrete actions.
- follow_up_questions: up to 3 short questions (under 80 characters) a business
  user could ask next to go deeper, answerable from the same approved data.
- charts: up to 2 charts that show the main findings. Use a query purpose and its
  column names exactly as listed. line for change over time (x is a date or period),
  bar for a few categories, hbar for many categories or long names. y: 1-3 numeric
  columns on the same scale (never a count next to a money amount). title states the
  message ("North branch evening sales fell from September"), not just the measure. caption:
  one sentence on what to see in the chart. When the results have a measure and its
  benchmark (the same month a year before, a target) as two columns, show both as y of
  one line chart and name the benchmark column in benchmark: it is drawn dashed.
  Our code draws every value from the query rows. No chart for a single number.
- chat_invitation: one short, friendly sentence (under 120 characters) that invites
  the user to ask you follow-up questions about this result in the chat.
- Data quality: our code checked the data (list below). Put every warning or fail
  that affects the answer in limitations, in plain words, and lower your
  confidence where it matters. Notes (info) are only worth mentioning when they
  concern the numbers you use, e.g. an unusual value in the period you discuss.
- Not possible: when the list below names parts of the request the platform
  cannot do yet, say so briefly in limitations instead of attempting them.
""" + ANSWER_IN_QUESTION_LANGUAGE


def run(state: WorkflowState, ctx: AgentContext, config: RunnableConfig) -> dict:
    plan = state["orchestrator"].payload
    analysis = state["sql_analysis"].payload
    results = {
        "queries": [
            {"purpose": q.purpose, "sql": q.sql, "columns": q.columns, "row_count": q.row_count,
             "rows": q.sample_rows, "rows_shown": len(q.sample_rows)}
            for q in analysis.queries
        ],
        "metrics": [m.model_dump(exclude_none=True) for m in analysis.metrics],
        "notes": analysis.notes,
    }
    dataset = ctx.dataset
    user = "\n\n".join([
        *([f"Data: {dataset.name}. {dataset.description}"
           + (f" Money amounts are in {dataset.currency}." if dataset.currency else "")] if dataset else []),
        f"Question: {state['question']}",
        f"Objective: {plan.objective}",
        "Assumptions:\n" + "\n".join(f"- {a}" for a in plan.assumptions) if plan.assumptions else "Assumptions: none",
        "Relationship checks:\n" + "\n".join(
            f"- {c.first_measure} vs {c.second_measure}, across {c.across}" for c in plan.relationship_checks
        ) if plan.relationship_checks else "Relationship checks: none (no correlation was computed)",
        f"Analysis results (JSON):\n{json.dumps(results, ensure_ascii=False, default=str)}",
        _quality_text(state),
        *_not_possible_text(state),
    ])
    ctx.log(NODE, f"Interpreting {len(analysis.queries)} results and {len(analysis.metrics)} metrics")
    report = ctx.llm.structured(NODE, InsightReport, system=SYSTEM_PROMPT, user=user)

    known = {m.name.lower() for m in analysis.metrics} | {q.purpose.lower() for q in analysis.queries}
    unsupported = [
        f"{finding.statement[:80]} -> {item}"
        for finding in report.verified_findings
        for item in finding.evidence
        if item.strip().lower() not in known
    ]
    checks = number_check.check_findings(
        report.verified_findings, analysis.metrics, analysis.queries, question=state["question"]
    )
    unmatched = [f"{report.verified_findings[c.finding].statement[:80]} -> {n}" for c in checks for n in c.unmatched]
    elsewhere = [n for c in checks for n in c.found_elsewhere]
    checked = sum(len(c.checked) for c in checks)

    reasons = []
    if unmatched:
        reasons.append(f"{len(unmatched)} numbers in verified findings are not in the analysis results")
        ctx.log(NODE, "Some numbers in the findings are not in the analysis results", level="warning",
                unmatched=unmatched)
    elif checked or elsewhere:
        ctx.log(NODE, f"All {checked + len(elsewhere)} numbers in the findings are in the analysis results"
                + (f" ({len(elsewhere)} from data the finding does not cite)" if elsewhere else ""))
    if unsupported:
        reasons.append(f"{len(unsupported)} evidence references do not match any metric or query")
        ctx.log(NODE, "Some evidence does not match the analysis", level="warning", unsupported=unsupported)
    if not report.verified_findings:
        reasons.append("no verified findings")
    if state["sql_analysis"].status is AgentStatus.NEEDS_REVIEW:
        reasons.append("the data analysis itself needs review")
    quality = state.get("data_quality")
    if quality is not None and quality.payload is not None and quality.payload.count("fail"):
        reasons.append(f"{quality.payload.count('fail')} data quality checks failed")

    evidence = [item for finding in report.verified_findings for item in finding.evidence]
    charts = chart_rules.charts_for(report.charts, analysis.queries, evidence)
    if report.charts and len(chart_rules.check_charts(report.charts, analysis.queries)) < len(report.charts):
        ctx.log(NODE, "Some charts did not match the query results and were left out", level="warning")
    if charts:
        ctx.log(NODE, "Charts: " + "; ".join(f"{c.title} ({c.type})" for c in charts)
                + ("" if chart_rules.check_charts(report.charts, analysis.queries) else " (chosen by code)"))

    ctx.log(NODE, f"{len(report.verified_findings)} verified findings, {len(report.hypotheses)} hypotheses")
    summary = report.headline if len(report.headline) <= 500 else report.headline[:497] + "..."
    return {NODE: InsightOutput(
        status=AgentStatus.NEEDS_REVIEW if reasons else AgentStatus.COMPLETED,
        summary=summary,
        error=("Needs review: " + "; ".join(reasons)) if reasons else None,
        next_action=NextAction.STOP,  # last agent of the workflow
        payload=report,
        finding_checks=checks,
        charts=charts,
    )}


def _quality_text(state: WorkflowState) -> str:
    quality = state.get("data_quality")
    report = quality.payload if quality is not None else None
    if report is None:
        return "Data quality: not checked."
    problems = report.problems
    if not problems:
        return f"Data quality: all {len(report.checks)} checks passed."
    lines = [f"- {c.status}: {c.detail}" + (f" ({c.scope})" if c.scope != "dataset" else "") for c in problems]
    return f"Data quality ({len(report.checks)} checks, problems only):\n" + "\n".join(lines)


def _not_possible_text(state: WorkflowState) -> list[str]:
    gaps = state["orchestrator"].capability_gaps
    if not gaps:
        return []
    return ["Not possible in this run:\n" + "\n".join(f"- {g.request}: {g.reason}" for g in gaps)]


INSIGHT_AGENT = Agent(
    node_id=NODE,
    run=run,
    output_model=InsightOutput,
    step_input=lambda state: {
        "objective": state["orchestrator"].payload.objective,
        "queries": [q.purpose for q in state["sql_analysis"].payload.queries],
        "metrics": len(state["sql_analysis"].payload.metrics),
    },
)
