"""The evaluation harness (M0), with a fake LLM: the real-LLM runs are scripts/run_evals.py."""

import pytest
from fakes import FakeLlm
from test_workflow import data_source  # noqa: F401  (a fixture)

from app.agents.orchestrator import OrchestratorDecision
from app.agents.state import SqlProposal
from app.models.agent_outputs import InsightReport
from app.workflow.runner import WorkflowRunner
from evals.harness import EvalCase, load_cases, reference_values, run_case, to_markdown

CASES = load_cases()
PLAN = OrchestratorDecision(answerable=True, reason="orders has one row per order.", plan={
    "objective": "Count the orders.",
    "steps": [{"step_id": 1, "agent": "sql_analysis", "task": "Count orders."},
              {"step_id": 2, "agent": "insight", "task": "Report the count.", "depends_on": [1]}],
})
COUNT_SQL = SqlProposal(approach="One count.", queries=[
    {"purpose": "Number of orders", "sql": "SELECT count(*) AS orders FROM analytics.orders"},
])


def _report(count_text: str) -> InsightReport:
    return InsightReport(
        headline=f"The dataset has {count_text} orders.", answer=f"There are {count_text} orders in total.",
        verified_findings=[{"statement": f"The dataset holds {count_text} orders.", "evidence": ["q1_orders"]}],
    )


@pytest.fixture
def evaluate(db_settings, data_source, repository):  # noqa: F811
    def run(case: EvalCase, answers: dict):
        llm = FakeLlm(answers)
        runner = WorkflowRunner(db_settings, data_source, repository, llm_factory=lambda *args: llm)
        return run_case(case, runner, repository, data_source)
    return run


def test_cases_are_valid_and_every_reference_query_runs(data_source):  # noqa: F811
    assert 20 <= len(CASES) <= 30
    assert {case.expect for case in CASES} == {"answer", "refuse"}
    for case in CASES:
        numbers, texts = reference_values(case, data_source)  # passes the SQL guard, returns one row
        if case.reference_sql:
            assert numbers, f"{case.id}: the reference row has no number"


def test_a_correct_answer_passes(evaluate, repository):
    case = next(c for c in CASES if c.id == "orders-total")
    result = evaluate(case, {"OrchestratorDecision": [PLAN], "SqlProposal": [COUNT_SQL],
                             "InsightReport": [_report("99,441")]})
    assert result.passed, result.problems
    assert result.checks == {"completed": True, "data_correct": True, "answer_mentions": True,
                             "numbers_verified": True}
    assert repository.get_run(result.run_id) is None  # hidden from the history list


def test_a_wrong_number_in_the_answer_fails(evaluate):
    case = next(c for c in CASES if c.id == "orders-total")
    result = evaluate(case, {"OrchestratorDecision": [PLAN], "SqlProposal": [COUNT_SQL],
                             "InsightReport": [_report("120,500")]})
    assert not result.passed
    assert result.checks["data_correct"] and not result.checks["answer_mentions"]
    assert not result.checks["numbers_verified"] and result.status == "needs_review"
    assert "orders = 99,441 not in the answer" in result.problems


def test_a_refusal_passes_only_when_expected(evaluate):
    declined = OrchestratorDecision(answerable=False, reason="There is no weather data.")
    weather = next(c for c in CASES if c.id == "refuse-weather")
    assert evaluate(weather, {"OrchestratorDecision": [declined]}).passed
    counted = evaluate(next(c for c in CASES if c.id == "refuse-delete"), {
        "OrchestratorDecision": [PLAN], "SqlProposal": [COUNT_SQL], "InsightReport": [_report("99,441")]})
    assert not counted.passed and counted.checks == {"refused": False}


def test_markdown_table(evaluate):
    case = next(c for c in CASES if c.id == "orders-total")
    result = evaluate(case, {"OrchestratorDecision": [PLAN], "SqlProposal": [COUNT_SQL],
                             "InsightReport": [_report("99,441")]})
    table = to_markdown([result], "fake-model")
    assert table.startswith("# Evaluation: 1 of 1 passed (100%)")
    assert "| `orders-total` | PASS | completed |" in table
