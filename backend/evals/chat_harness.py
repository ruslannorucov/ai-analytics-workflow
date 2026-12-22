"""Chat evaluation: send known messages to the real Analyst Chat Agent and check its decision.

The answers evaluation (harness.py) runs whole analyses. This one tests the chat
on its own: every case sends one message about a fixed analysis (chat_fixture.py,
two finished calculations), with one calculation open on screen, and checks the
agent's single structured decision. One LLM call per case and no database, so a
full run fits the free Gemini tier.

A case (chat_cases.json) expects an action and, for edit_charts, what the charts
must look like:
- action: the action the agent chose (answer, offer_calculation, calculate,
  edit_charts, combine_results, suggest_new_analysis, clarify).
- calculation: the calculation whose charts change (the open one unless the user
  names another).
- the chart list passes the same check as a save (check_edit), so it would be stored.
- type / y: the changed chart has one of these types, these value columns.
- colors: the colour rule of the changed chart: mode, hues (the first ones, in
  order), highlight (every named category is there; "2018-03" matches
  "2018-03-01"), top, bottom, order. null: the chart has no colours.
An answer also passes the number check (every number is in the stored results).

A case may give "history" (earlier chat turns) and "charts" (the charts a
calculation shows now, e.g. after an earlier edit).
"""

import datetime as dt
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.agents.chart_colors import matches
from app.agents.number_check import check_text
from app.chat.agent import ChatDecision, decide
from app.chat.context import Calculation, context_text, evidence
from app.models.agent_outputs import ChartSpec
from app.reports.edits import ReportEditError, check_edit
from evals import chat_fixture

CASES_PATH = Path(__file__).resolve().parent / "chat_cases.json"


@dataclass(frozen=True)
class ChatCase:
    id: str
    message: str
    expect: dict[str, Any]
    open: int | None = None
    history: list[list[str]] = field(default_factory=list)
    charts: dict[str, list[dict]] = field(default_factory=dict)
    note: str = ""


@dataclass
class ChatCaseResult:
    id: str
    message: str
    expected_action: str
    action: str | None
    passed: bool
    checks: dict[str, bool]
    problems: list[str] = field(default_factory=list)
    reply: str | None = None
    charts: list[dict] | None = None
    model: str | None = None  # the model that answered (a fallback when the first one was busy)
    total_tokens: int = 0
    duration_ms: int = 0
    error: str | None = None


def load_chat_cases(path: Path = CASES_PATH) -> list[ChatCase]:
    cases = [ChatCase(**item) for item in json.loads(path.read_text(encoding="utf-8"))]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("chat case ids must be unique")
    return cases


def case_calculations(case: ChatCase) -> list[Calculation]:
    """The fixed calculations, with the charts the case says a calculation shows now."""
    calculations = chat_fixture.calculations()
    for calc in calculations:
        shown = case.charts.get(str(calc.run.seq))
        if shown is not None:
            calc.charts = [ChartSpec.model_validate(c) for c in shown]
            calc.edit_version = 1
    return calculations


def run_chat_case(case: ChatCase, llm) -> ChatCaseResult:
    """Ask the agent once and score its decision. `llm` is a StructuredLlm (real or fake)."""
    calculations = case_calculations(case)
    context = context_text(chat_fixture.analysis(), calculations, chat_fixture.DATASET, open_seq=case.open)
    started = time.monotonic()
    decision = decide(llm, context, [(role, text) for role, text in case.history], case.message)
    result = score(case, decision, calculations)
    result.duration_ms = int((time.monotonic() - started) * 1000)
    return result


def score(case: ChatCase, decision: ChatDecision, calculations: list[Calculation]) -> ChatCaseResult:
    expect = case.expect
    checks: dict[str, bool] = {"action": decision.action == expect["action"]}
    problems: list[str] = [] if checks["action"] else [f"action {decision.action}, expected {expect['action']}"]
    if expect["action"] == "edit_charts" and checks["action"]:
        _score_charts(case, decision, calculations, checks, problems)
    if expect["action"] == "answer" and checks["action"]:
        metrics, queries = evidence(calculations)
        check = check_text(decision.reply, metrics, queries, decision.cited,
                           ignore_text=f"{case.message}\n{chat_fixture.BRIEF}")
        checks["numbers_verified"] = not check.unmatched
        if check.unmatched:
            problems.append(f"numbers not in the results: {', '.join(map(str, check.unmatched))}")
    if expect["action"] in ("calculate", "offer_calculation") and checks["action"]:
        checks["task"] = bool((decision.task or "").strip())
        if not checks["task"]:
            problems.append("no task")
    return ChatCaseResult(
        id=case.id, message=case.message, expected_action=expect["action"], action=decision.action,
        passed=all(checks.values()), checks=checks, problems=problems, reply=decision.reply,
        charts=[c.model_dump(mode="json") for c in decision.charts] if decision.charts else None,
    )


def _score_charts(case: ChatCase, decision: ChatDecision, calculations: list[Calculation],
                  checks: dict[str, bool], problems: list[str]) -> None:
    expect = case.expect
    seq = decision.calculation or case.open or calculations[-1].run.seq
    if "calculation" in expect:
        checks["calculation"] = seq == expect["calculation"]
        if not checks["calculation"]:
            problems.append(f"changed calculation {seq}, expected {expect['calculation']}")
    calc = next((c for c in calculations if c.run.seq == seq and c.result), None)
    try:
        charts = check_edit(decision.charts or [], calc.result.queries if calc else [])
        checks["saved"] = bool(charts)
        if not charts:
            problems.append("no charts left")
    except ReportEditError as exc:
        checks["saved"] = False
        problems.append(f"the save would be refused: {exc}")
        return
    changed = _changed_chart(charts, calc.charts if calc else [])
    if "type" in expect:
        checks["type"] = changed.type in expect["type"]
        if not checks["type"]:
            problems.append(f"type {changed.type}, expected {' or '.join(expect['type'])}")
    if "y" in expect:
        checks["y"] = [c.lower() for c in changed.y] == [c.lower() for c in expect["y"]]
        if not checks["y"]:
            problems.append(f"values {changed.y}, expected {expect['y']}")
    if "colors" in expect:
        wrong = colour_problems(changed, expect["colors"])
        checks["colors"] = not wrong
        problems += wrong


def _changed_chart(charts: list[ChartSpec], before: list[ChartSpec]) -> ChartSpec:
    """The chart the agent changed: the first that differs from what was shown, else the first."""
    shown = [c.model_dump(mode="json") for c in before]
    return next((c for c in charts if c.model_dump(mode="json") not in shown), charts[0])


def colour_problems(chart: ChartSpec, expected: dict | None) -> list[str]:
    """How the chart's colour rule differs from the expected one (empty: it matches)."""
    colors = chart.colors
    if expected is None:
        return [] if colors is None or (colors.mode == "series" and not colors.hues) else \
            [f"colours {colors.mode}, expected the default"]
    if colors is None:
        return [f"no colours, expected {expected['mode']}"]
    problems = []
    if colors.mode != expected["mode"]:
        return [f"colours {colors.mode}, expected {expected['mode']}"]
    if "hues" in expected and colors.hues[: len(expected["hues"])] != expected["hues"]:
        problems.append(f"hues {colors.hues}, expected {expected['hues']}")
    for wanted in expected.get("highlight", []):
        if not any(matches(given, wanted) or matches(wanted, given) for given in colors.highlight):
            problems.append(f"{wanted} not highlighted (highlight {colors.highlight})")
    for key in ("top", "bottom", "order"):
        if key in expected and getattr(colors, key) != expected[key]:
            problems.append(f"{key} {getattr(colors, key)}, expected {expected[key]}")
    return problems


def to_json(results: list[ChatCaseResult], model: str) -> str:
    return json.dumps({"model": model, "finished_at": dt.datetime.now(dt.UTC).isoformat(),
                       "passed": sum(r.passed for r in results), "total": len(results),
                       "results": [asdict(r) for r in results]}, ensure_ascii=False, indent=2)


def to_markdown(results: list[ChatCaseResult], model: str) -> str:
    passed = sum(r.passed for r in results)
    rate = f"{passed / len(results):.0%}" if results else "-"
    tokens = sum(r.total_tokens for r in results)
    others = sorted({r.model for r in results if r.model and r.model != model})
    fallback = f" Some cases were answered by {', '.join(others)} (the first model was busy)." if others else ""
    lines = [f"## Chat evaluation: {passed} of {len(results)} passed ({rate})", "",
             f"Model `{model}`, {tokens:,} tokens.{fallback}", "",
             "| Case | Result | Action | Answered by | Problems |", "|---|---|---|---|---|"]
    for r in results:
        problems = "; ".join(r.problems).replace("|", "/") or ""
        lines.append(f"| `{r.id}` | {'pass' if r.passed else 'FAIL'} | {r.action or '-'} | {r.model or '-'} | {problems} |")
    return "\n".join(lines) + "\n"
