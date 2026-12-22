"""The chat evaluation's cases and scoring (no LLM: the real run is scripts/run_chat_evals.py)."""

import pytest
from fakes import FakeLlm

from app.chat.agent import ChatDecision
from app.models.agent_outputs import ChartColors
from evals.chat_harness import (
    case_calculations,
    colour_problems,
    load_chat_cases,
    run_chat_case,
    score,
)

CASES = load_chat_cases()
ACTIONS = {"answer", "clarify", "offer_calculation", "calculate", "edit_charts", "combine_results",
           "suggest_new_analysis"}


def ideal(case) -> ChatDecision:
    """The decision a perfect agent would make: what the case expects, and nothing else."""
    expect = case.expect
    fields = {"action": expect["action"], "reply": "Done."}
    if expect["action"] in ("calculate", "offer_calculation"):
        fields |= {"task": "Late rate by city in 2018.", "title": "Late rate by city"}
    if expect["action"] == "edit_charts":
        seq = expect.get("calculation", case.open)
        calc = next(c for c in case_calculations(case) if c.run.seq == seq)
        chart = calc.charts[0].model_copy(update={
            "type": expect.get("type", [calc.charts[0].type])[0],
            "y": expect.get("y", calc.charts[0].y),
            "colors": None if expect["colors"] is None else ChartColors.model_validate(expect["colors"]),
        })
        fields |= {"calculation": seq, "charts": [chart]}
    return ChatDecision.model_validate(fields)


def test_the_cases_are_well_formed():
    assert len(CASES) >= 30
    for case in CASES:
        assert case.expect["action"] in ACTIONS, case.id
        assert case.open in (1, 2), case.id
        if case.expect["action"] == "edit_charts":
            assert "colors" in case.expect, case.id
    phrasings = [c for c in CASES if c.expect["action"] == "combine_results"]
    assert len(phrasings) >= 5  # several languages and wordings


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_a_perfect_decision_passes_every_case(case):
    result = score(case, ideal(case), case_calculations(case))
    assert result.passed, result.problems


def test_a_real_run_asks_once_and_scores_the_decision():
    case = next(c for c in CASES if c.id == "highlight-month-az")
    llm = FakeLlm({"ChatDecision": [ideal(case)]})
    result = run_chat_case(case, llm)
    assert result.passed and len(llm.calls) == 1
    assert "The user has calculation 1 open on screen." in llm.calls[0]["user"]
    assert "Martı qırmızı ilə vurğula." in llm.calls[0]["user"]


def test_wrong_decisions_fail_with_the_reason():
    case = next(c for c in CASES if c.id == "highlight-month-en")
    calcs = case_calculations(case)
    decision = ideal(case)
    blue = decision.model_copy(deep=True)
    blue.charts[0].colors.hues = ["blue"]
    assert score(case, blue, calcs).problems == ["hues ['blue'], expected ['red']"]

    unknown = decision.model_copy(deep=True)
    unknown.charts[0].colors.highlight = ["2019-03"]
    result = score(case, unknown, calcs)
    assert not result.passed and "the save would be refused" in result.problems[0]

    line = decision.model_copy(deep=True)
    line.charts[0].type = "line"  # a highlight on a line cannot be drawn
    assert not score(case, line, calcs).checks["saved"]

    answer = ChatDecision(action="answer", reply="It was 19.0%.")
    assert score(case, answer, calcs).problems == ["action answer, expected edit_charts"]


def test_an_answer_must_use_stored_numbers():
    case = next(c for c in CASES if c.id == "answer-peak")
    calcs = case_calculations(case)
    good = ChatDecision(action="answer", reply="March 2018, at 19.0%.", cited=["late_rate_peak_pct"])
    bad = ChatDecision(action="answer", reply="March 2018, at 27.3%.", cited=["late_rate_peak_pct"])
    assert score(case, good, calcs).passed
    result = score(case, bad, calcs)
    assert not result.passed and result.problems == ["numbers not in the results: 27.3"]


def test_colour_rules_compare_what_matters():
    chart = case_calculations(CASES[0])[1].charts[0]
    shaded = chart.model_copy(update={"colors": ChartColors(mode="by_value", hues=["blue"])})
    assert colour_problems(shaded, {"mode": "by_value"}) == []
    assert colour_problems(shaded, {"mode": "by_value", "order": "low_dark"}) == ["order high_dark, expected low_dark"]
    assert colour_problems(shaded, None) == ["colours by_value, expected the default"]
    assert colour_problems(chart, None) == []
    marked = chart.model_copy(update={"colors": ChartColors(mode="highlight", highlight=["2018-03-01"])})
    assert colour_problems(marked, {"mode": "highlight", "highlight": ["2018-03"]}) == []
