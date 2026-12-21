"""Quality evaluation: ask the real agents known questions and score their answers.

Unit tests use a fake LLM, so they prove the code works but say nothing about
the quality of the answers. This harness runs the real workflow (real LLM, SQL
approved automatically) on the questions in cases.json and checks each answer
against numbers computed by our own reference SQL. Run it before and after a
change to prompts, models or agents: a lower pass rate means the change made the
answers worse.

A case expects either
- "answer" (default): the run completes, and every value of its reference SQL
  (one row; numeric columns are numbers, text columns are names such as "SP")
  is found
    1. in the data the agents retrieved (metrics and query rows): data_correct
    2. in the report the user reads (headline, answer, verified findings): answer_mentions
  and no number of a verified finding is missing from its evidence: numbers_verified.
  A case without reference SQL only needs a completed run with verified findings.
- "refuse": the Orchestrator declines the question and no SQL runs.

Each case names its dataset (default "ecommerce", the Olist data); its question
and reference SQL run on that dataset.

Numbers match within the case's relative tolerance (default 0.5 %), so
"6.8%" in an answer matches a reference value of 6.77.
"""

import datetime as dt
import json
import math
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.agents import ApprovalDecision
from app.agents.number_check import numbers_in
from app.datasource import DataSource
from app.history import RunRepository
from app.models.enums import NodeId, RunStatus
from app.workflow.runner import WorkflowRunner

CASES_PATH = Path(__file__).resolve().parent / "cases.json"
QUESTION_PREFIX = "[eval] "
DEFAULT_TOLERANCE = 0.005
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]


@dataclass(frozen=True)
class EvalCase:
    id: str
    question: str
    expect: Literal["answer", "refuse"] = "answer"
    dataset: str = "ecommerce"
    reference_sql: str | None = None
    tolerance: float = DEFAULT_TOLERANCE
    note: str = ""


@dataclass
class CaseResult:
    id: str
    question: str
    expect: str
    passed: bool
    status: str
    checks: dict[str, bool]
    expected: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    headline: str | None = None
    run_id: str | None = None
    duration_ms: int | None = None
    total_tokens: int = 0
    cost_estimate_usd: float | None = None
    error: str | None = None


def load_cases(path: Path = CASES_PATH) -> list[EvalCase]:
    cases = [EvalCase(**item) for item in json.loads(path.read_text(encoding="utf-8"))]
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("case ids must be unique")
    return cases


def reference_values(case: EvalCase, data_source: DataSource) -> tuple[dict[str, float], dict[str, str]]:
    """The expected numbers and names: the one row of the case's reference SQL."""
    if not case.reference_sql:
        return {}, {}
    result = data_source.execute_query(case.reference_sql)
    if result.row_count != 1:
        raise ValueError(f"{case.id}: reference SQL must return one row, got {result.row_count}")
    numbers, texts = {}, {}
    for column, value in zip(result.columns, result.rows[0]):
        if isinstance(value, (int, float)) or hasattr(value, "as_integer_ratio"):  # int, float, Decimal
            numbers[column] = float(value)
        elif value is not None:
            texts[column] = str(value).strip()
    return numbers, texts


def run_case(
    case: EvalCase,
    runner: WorkflowRunner,
    repository: RunRepository,
    data_source: DataSource | None = None,
    *,
    model: str | None = None,
    max_approvals: int = 4,
    hide: bool = True,
) -> CaseResult:
    """Run one case through the real workflow, approving its plan and SQL, and score it.

    data_source runs the reference SQL; default: the Data Source of the case's dataset.
    """
    numbers, texts = reference_values(case, data_source or runner.datasets.data_source(case.dataset))
    outcome = runner.submit(QUESTION_PREFIX + case.question, model=model, dataset=case.dataset)
    approvals = 0
    while outcome.status is RunStatus.AWAITING_APPROVAL and approvals < max_approvals:
        approvals += 1
        outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    run = repository.get_run(outcome.run_id)
    steps = repository.list_steps(outcome.run_id)
    result = score(case, run.status, steps, numbers, texts)
    result.run_id = str(run.id)
    result.duration_ms = run.duration_ms
    result.total_tokens = run.total_tokens
    result.cost_estimate_usd = float(run.cost_estimate_usd) if run.cost_estimate_usd is not None else None
    result.error = run.error
    if hide and run.status not in (RunStatus.AWAITING_APPROVAL, RunStatus.RUNNING, RunStatus.PENDING):
        repository.hide_run(run.id)  # keeps the history list clean; tokens still count
    return result


def score(case: EvalCase, status: RunStatus, steps, numbers: dict[str, float], texts: dict[str, str]) -> CaseResult:
    """Score a finished run from its recorded steps (no LLM, no database)."""
    outputs = {step.node_id: step.output for step in steps if step.output}  # the last output per node
    ran_sql = any(step.node_id == NodeId.SQL_ANALYSIS and (step.output or {}).get("payload") for step in steps)
    result = CaseResult(id=case.id, question=case.question, expect=case.expect, passed=False,
                        status=status.value, checks={}, expected={**numbers, **texts})

    if case.expect == "refuse":
        refused = status is RunStatus.FAILED and not ran_sql and NodeId.ORCHESTRATOR in outputs \
            and (outputs[NodeId.ORCHESTRATOR].get("payload") is None)
        result.checks = {"refused": refused}
        result.passed = refused
        if not refused:
            result.problems.append("expected the Orchestrator to decline the question")
        return result

    insight = outputs.get(NodeId.INSIGHT) or {}
    report = insight.get("payload") or {}
    analysis = (outputs.get(NodeId.SQL_ANALYSIS) or {}).get("payload") or {}
    result.headline = report.get("headline")

    data_numbers = _analysis_numbers(analysis)
    report_text = " ".join(
        [report.get("headline", ""), report.get("answer", "")]
        + [f.get("statement", "") for f in report.get("verified_findings", [])]
    )
    text_numbers = [value for number in numbers_in(report_text) for value in _scaled(number)]

    checks = {"completed": status is RunStatus.COMPLETED}
    if numbers or texts:
        missing_data = [k for k, v in numbers.items() if not _close_to_any(v, data_numbers, case.tolerance)]
        missing_text = [k for k, v in numbers.items() if not _close_to_any(v, text_numbers, case.tolerance)]
        missing_names = [k for k, v in texts.items() if not _mentions(report_text, v)]
        checks["data_correct"] = not missing_data
        checks["answer_mentions"] = not missing_text and not missing_names
        result.problems += [f"{k} = {_short(numbers[k])} not in the retrieved data" for k in missing_data]
        result.problems += [f"{k} = {_short(numbers[k])} not in the answer" for k in missing_text]
        result.problems += [f"{k} = {texts[k]!r} not named in the answer" for k in missing_names]
    else:
        checks["has_verified_findings"] = bool(report.get("verified_findings"))
    unmatched = [n for c in insight.get("finding_checks", []) for n in c.get("unmatched", [])]
    checks["numbers_verified"] = not unmatched
    if unmatched:
        result.problems.append(f"numbers in findings not in their evidence: {', '.join(unmatched)}")
    if status is not RunStatus.COMPLETED:
        result.problems.insert(0, f"run ended as {status.value}")

    result.checks = checks
    result.passed = all(checks.values())
    return result


def summary(results: list[CaseResult], model: str) -> dict[str, Any]:
    passed = sum(r.passed for r in results)
    costs = [r.cost_estimate_usd for r in results if r.cost_estimate_usd is not None]
    return {
        "model": model,
        "finished_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "cases": len(results),
        "passed": passed,
        "pass_rate": round(passed / len(results), 3) if results else None,
        "total_tokens": sum(r.total_tokens for r in results),
        "cost_estimate_usd": round(sum(costs), 6) if costs else None,
    }


def to_json(results: list[CaseResult], model: str) -> str:
    return json.dumps({"summary": summary(results, model), "results": [asdict(r) for r in results]},
                      ensure_ascii=False, indent=2)


def to_markdown(results: list[CaseResult], model: str) -> str:
    s = summary(results, model)
    lines = [
        f"# Evaluation: {s['passed']} of {s['cases']} passed ({(s['pass_rate'] or 0):.0%})",
        "",
        f"Model `{model}`, {s['total_tokens']:,} tokens"
        + (f", cost estimate ${s['cost_estimate_usd']:.4f}" if s["cost_estimate_usd"] is not None else "")
        + f", {s['finished_at']}.",
        "",
        "| Case | Result | Status | Checks | Problems |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        checks = ", ".join(f"{name} {'✓' if ok else '✗'}" for name, ok in r.checks.items())
        problems = "; ".join(r.problems) or ""
        lines.append(f"| `{r.id}` | {'PASS' if r.passed else 'FAIL'} | {r.status} | {checks} | {_cell(problems)} |")
    return "\n".join(lines) + "\n"


# -- helpers -----------------------------------------------------------------------------


def _analysis_numbers(analysis: dict) -> list[float]:
    values = [m.get("value") for m in analysis.get("metrics", [])]
    for query in analysis.get("queries", []):
        values.append(query.get("row_count"))
        values += [v for row in query.get("sample_rows", []) for v in row.values()]
    return [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)]


def _scaled(number) -> list[float]:
    return [reading * scale for reading in number.readings for scale in number.scales]


def _close_to_any(expected: float, candidates: list[float], tolerance: float) -> bool:
    """Within the relative tolerance, or equal after rounding to 2 decimals (small values)."""
    for value in candidates:
        for form in (value, value / 100, value * 100):  # 0.0677 vs 6.77 %
            if abs(abs(form) - abs(expected)) <= max(tolerance * abs(expected), 0.005):
                return True
    return False


def _mentions(text: str, expected: str) -> bool:
    """Is a name (e.g. "SP", "health_beauty", "2017-11") in the text? Case, spaces and '_' are ignored."""
    haystack = _plain(text)
    options = [expected]
    month = re.fullmatch(r"(\d{4})-(\d{2})(?:-01)?", expected)
    if month:
        year, number = month.groups()
        options += [f"{_MONTHS[int(number) - 1]} {year}", f"{_MONTHS[int(number) - 1][:3]} {year}"]
    return any(_plain(option) in haystack for option in options)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _short(value: float) -> str:
    return f"{value:,.4g}" if abs(value) < 1000 else f"{value:,.0f}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|")
