"""The LangGraph workflow end to end, with a fake LLM and the real local database.

Every path a run can take: approved, revised after feedback, rejected, SQL guard
errors, database errors, unanswerable questions, crashes and needs_review.
Test runs stay in app.runs with questions starting with "[test]".
"""

import json
import re

import pytest
from fakes import TOKENS_PER_CALL, FakeLlm

from app.agents import ApprovalDecision
from app.agents.orchestrator import OrchestratorDecision
from app.agents.state import SqlProposal
from app.datasource import DataSourceConnectionError
from app.models.agent_outputs import InsightReport
from app.models.enums import RunStatus, StepStatus
from app.workflow.runner import RunNotResumableError, WorkflowRunner

QUESTION = "[test] Analyze why customer delivery delays increased during the last three months."

MONTHLY_SQL = """
SELECT purchase_month, count(*) AS orders,
       round(100.0 * count(*) FILTER (WHERE is_late) / count(*), 2) AS late_rate_pct
FROM analytics.order_delivery
WHERE order_status = 'delivered' AND order_delivered_customer_date IS NOT NULL
  AND purchase_month BETWEEN '2017-10-01' AND '2018-08-01'
GROUP BY purchase_month ORDER BY purchase_month
"""
STATE_SQL = """
SELECT customer_state, count(*) AS orders, round(avg(delay_days), 2) AS avg_delay_days
FROM analytics.order_delivery WHERE is_late GROUP BY customer_state ORDER BY orders DESC
"""

PLAN = OrchestratorDecision(
    answerable=True,
    reason="order_delivery has delivery dates and lateness per order.",
    plan={
        "objective": "Measure how the late delivery rate changed in the last three complete months and where.",
        "steps": [
            {"step_id": 1, "agent": "sql_analysis", "task": "Monthly late delivery rate."},
            {"step_id": 2, "agent": "sql_analysis", "task": "Late orders by customer state."},
            {"step_id": 3, "agent": "insight", "task": "Explain the change.", "depends_on": [1, 2]},
        ],
        "required_views": ["order_delivery", "not_a_view"],
        "assumptions": ["The last three complete months are June to August 2018."],
    },
)
SQL = SqlProposal(
    approach="Trend by month, then by state.",
    queries=[
        {"purpose": "Monthly late delivery rate", "sql": MONTHLY_SQL},
        {"purpose": "Late orders by customer state", "sql": STATE_SQL},
    ],
)
REPORT = InsightReport(
    headline="Late deliveries rose in early 2018.",
    answer="The late delivery rate peaked in the first months of 2018.",
    verified_findings=[{
        "statement": "The late rate peaked in 2018.",
        "evidence": ["q1_late_rate_pct_peak", "Monthly late delivery rate"],
    }],
    hypotheses=[{
        "statement": "Carrier capacity was short.", "rationale": "Delays rose with volume.",
        "how_to_verify": "Compare carrier transit days by month.", "confidence": "medium",
    }],
)


@pytest.fixture
def make_runner(db_settings, datasets, repository):
    def make(answers: dict[str, list], **overrides) -> tuple[WorkflowRunner, FakeLlm]:
        llm = FakeLlm(answers)
        settings = db_settings.model_copy(update=overrides)
        runner = WorkflowRunner(settings, datasets, repository, llm_factory=lambda model, budget, observer: llm)
        return runner, llm

    return make


def _answers(sql=None, report=None, plan=None):
    return {
        "OrchestratorDecision": [plan or PLAN],
        "SqlProposal": list(sql or [SQL]),
        "InsightReport": [report or REPORT],
    }


def _step(repository, run_id, node_id):
    return next(s for s in repository.list_steps(run_id) if s.node_id == node_id)


def _events(repository, run_id):
    return [(e.event_type, e.node_id) for e in repository.list_events(run_id) if e.event_type != "log"]


def test_approved_run_completes_and_records_everything(make_runner, repository):
    runner, llm = make_runner(_answers())
    outcome = runner.submit(QUESTION)

    # 1. The run pauses before any SQL runs.
    assert outcome.status is RunStatus.AWAITING_APPROVAL
    request = outcome.approval_request
    assert request["kind"] == "sql_approval" and request["node_id"] == "sql_analysis"
    assert [q["purpose"] for q in request["queries"]] == ["Monthly late delivery rate", "Late orders by customer state"]
    assert all("LIMIT" in q["sql"] for q in request["queries"])  # the guarded SQL is what the reviewer sees
    assert repository.get_run(outcome.run_id).status is RunStatus.AWAITING_APPROVAL
    steps = repository.list_steps(outcome.run_id)
    assert [(s.node_id, s.status) for s in steps] == [
        ("orchestrator", StepStatus.COMPLETED), ("excel", StepStatus.SKIPPED),
        ("sql_analysis", StepStatus.AWAITING_APPROVAL),
    ]
    assert steps[0].output["payload"]["required_views"] == ["order_delivery"]  # unknown view dropped

    # 2. Approve: the SQL runs, Pandas computes metrics, the Insight Agent answers.
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.status is RunStatus.COMPLETED, outcome.error
    assert len(llm.calls_for("SqlProposal")) == 1  # resuming did not ask the LLM again

    run = repository.get_run(outcome.run_id)
    assert run.status is RunStatus.COMPLETED and run.final_result["payload"]["headline"] == REPORT.headline
    assert run.total_tokens == 3 * TOKENS_PER_CALL.total_tokens
    # Cost estimate: the run's tokens at the price of its model (USD per 1M tokens).
    price = runner.settings.model_price(run.model)
    expected_cost = (3 * TOKENS_PER_CALL.input_tokens * price.input_per_million
                     + 3 * TOKENS_PER_CALL.output_tokens * price.output_per_million) / 1_000_000
    assert run.cost_estimate_usd == expected_cost > 0
    completed = [e for e in repository.list_events(outcome.run_id) if e.event_type == "run_completed"][0]
    assert completed.payload["cost_estimate_usd"] == float(expected_cost)
    steps = repository.list_steps(outcome.run_id)
    assert [(s.node_id, s.status, s.attempt) for s in steps] == [
        ("orchestrator", StepStatus.COMPLETED, 1),
        ("excel", StepStatus.SKIPPED, 1),  # a database, not an uploaded file
        ("sql_analysis", StepStatus.COMPLETED, 1),
        ("data_quality", StepStatus.COMPLETED, 1),
        ("insight", StepStatus.COMPLETED, 1),
    ]
    analysis = steps[2].output["payload"]
    assert [q["row_count"] for q in analysis["queries"]][0] == 11
    metrics = {m["name"]: m["value"] for m in analysis["metrics"]}
    assert metrics["q1_periods"] == 11 and "q1_late_rate_pct_peak" in metrics
    assert "q2_avg_delay_days_max" in metrics

    assert _events(repository, outcome.run_id) == [
        ("run_started", None),
        ("node_started", "orchestrator"), ("node_completed", "orchestrator"), ("node_skipped", "excel"),
        ("data_passed", "orchestrator"),
        ("node_started", "sql_analysis"), ("awaiting_approval", "sql_analysis"),
        ("approval_received", "sql_analysis"),
        ("node_completed", "sql_analysis"), ("data_passed", "sql_analysis"),
        ("node_started", "data_quality"), ("node_completed", "data_quality"), ("data_passed", "data_quality"),
        ("node_started", "insight"), ("node_completed", "insight"),
        ("run_completed", None),
    ]
    logs = [e.payload["message"] for e in repository.list_events(outcome.run_id) if e.event_type == "log"]
    assert any("Query 1 returned 11 rows" in message for message in logs)

    # The Insight Agent saw the real query rows and metric names.
    insight_prompt = llm.calls_for("InsightReport")[0]["user"]
    assert "q1_late_rate_pct_latest" in insight_prompt and "2018-08-01" in insight_prompt
    # The report chose no chart, so our code suggested one from the real rows: a monthly line.
    [chart] = steps[4].output["charts"][:1]
    assert chart["query"] == "Monthly late delivery rate" and chart["type"] == "line"


STATE_REVIEWS_SQL = """
SELECT d.customer_state, count(*) AS orders,
       round(100.0 * count(*) FILTER (WHERE d.is_late) / count(*), 2) AS late_rate_pct,
       round(avg(r.review_score), 2) AS avg_review_score
FROM analytics.order_delivery d JOIN analytics.order_reviews r ON r.order_id = d.order_id
WHERE d.order_status = 'delivered' AND d.is_late IS NOT NULL
GROUP BY d.customer_state ORDER BY d.customer_state
"""


def test_plan_approval_comes_before_any_sql(make_runner, repository):
    runner, llm = make_runner(_answers(), plan_approval=True)
    outcome = runner.submit(QUESTION)

    assert outcome.status is RunStatus.AWAITING_APPROVAL
    request = outcome.approval_request
    assert request["kind"] == "plan_approval" and request["node_id"] == "orchestrator"
    assert request["attempt"] == 1 and request["max_attempts"] == 3
    assert [s["task"] for s in request["plan"]["steps"]][0] == "Monthly late delivery rate."
    assert request["route"] == ["orchestrator", "sql_analysis", "data_quality", "insight"]
    assert llm.calls_for("SqlProposal") == []  # no SQL before the plan is approved
    assert [(s.node_id, s.status) for s in repository.list_steps(outcome.run_id)] == [
        ("orchestrator", StepStatus.AWAITING_APPROVAL)]

    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.status is RunStatus.AWAITING_APPROVAL and outcome.approval_request["kind"] == "sql_approval"
    assert len(llm.calls_for("OrchestratorDecision")) == 1  # resuming did not plan again
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.status is RunStatus.COMPLETED, outcome.error

    events = _events(repository, outcome.run_id)
    assert events[:7] == [
        ("run_started", None), ("node_started", "orchestrator"), ("awaiting_approval", "orchestrator"),
        ("approval_received", "orchestrator"), ("node_completed", "orchestrator"), ("node_skipped", "excel"),
        ("data_passed", "orchestrator"),
    ]
    assert [s.node_id for s in repository.list_steps(outcome.run_id)] == [
        "orchestrator", "excel", "sql_analysis", "data_quality", "insight"]


def test_plan_feedback_plans_again(make_runner):
    shorter = PLAN.model_copy(deep=True)
    shorter.plan.steps = [shorter.plan.steps[0], shorter.plan.steps[2]]
    shorter.plan.steps[1].depends_on = [1]
    runner, llm = make_runner(
        {**_answers(), "OrchestratorDecision": [PLAN, shorter]}, plan_approval=True)
    outcome = runner.submit(QUESTION)
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=False, feedback="Skip the states."))

    assert outcome.status is RunStatus.AWAITING_APPROVAL
    request = outcome.approval_request
    assert request["kind"] == "plan_approval" and request["attempt"] == 2 and len(request["plan"]["steps"]) == 2
    second_prompt = llm.calls_for("OrchestratorDecision")[1]["user"]
    assert "Write a new plan that does this: Skip the states." in second_prompt
    assert "Late orders by customer state." in second_prompt  # the previous plan is shown to the LLM

    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.approval_request["kind"] == "sql_approval"


def test_rejected_plan_ends_the_run(make_runner, repository):
    runner, llm = make_runner(_answers(), plan_approval=True)
    outcome = runner.submit(QUESTION)
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=False))

    assert outcome.status is RunStatus.REJECTED and outcome.error == "The reviewer rejected the plan."
    assert [(s.node_id, s.status) for s in repository.list_steps(outcome.run_id)] == [
        ("orchestrator", StepStatus.REJECTED), ("excel", StepStatus.SKIPPED), ("sql_analysis", StepStatus.SKIPPED),
        ("data_quality", StepStatus.SKIPPED), ("insight", StepStatus.SKIPPED),
    ]
    assert llm.calls_for("SqlProposal") == []


def test_too_many_plan_changes_fail_the_run(make_runner):
    runner, llm = make_runner({**_answers(), "OrchestratorDecision": [PLAN, PLAN]}, plan_approval=True,
                              plan_max_attempts=2)
    outcome = runner.submit(QUESTION)
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=False, feedback="Again."))
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=False, feedback="And again."))

    assert outcome.status is RunStatus.FAILED and outcome.error == "No approved plan after 2 attempts."
    assert len(llm.calls_for("OrchestratorDecision")) == 2


def test_unanswerable_question_needs_no_plan_approval(make_runner):
    no = OrchestratorDecision(answerable=False, reason="There is no weather data.")
    runner, _ = make_runner(_answers(plan=no), plan_approval=True)
    outcome = runner.submit("[test] What will the weather be tomorrow?")
    assert outcome.status is RunStatus.FAILED and outcome.error == "There is no weather data."


def test_chat_runs_skip_plan_approval(make_runner, repository):
    analysis, _ = repository.create_analysis(QUESTION, "test-model", "ecommerce")
    run = repository.create_run("[test] Only the last month?", "test-model", analysis_id=analysis.id, trigger="chat")
    runner, _ = make_runner(_answers(), plan_approval=True)
    outcome = runner.start(run.id)
    assert outcome.approval_request["kind"] == "sql_approval"  # the chat question goes straight to the SQL


def test_chat_calculation_posts_its_result_in_the_chat(make_runner, repository):
    analysis, first = repository.create_analysis(QUESTION, "test-model", "ecommerce")
    repository.finish_run(first.id, RunStatus.FAILED, error="stopped in test")
    runner, _ = make_runner({"OrchestratorDecision": [PLAN, PLAN], "SqlProposal": [SQL, SQL], "InsightReport": [REPORT]})

    run = repository.create_run("[test] Only the last month?", "test-model", analysis_id=analysis.id, trigger="chat")
    outcome = runner.start(run.id)
    outcome = runner.resume(run.id, ApprovalDecision(approved=True))
    assert outcome.status is RunStatus.COMPLETED
    [message] = repository.list_messages(analysis.id)
    assert (message.role, message.kind, message.run_id) == ("assistant", "answer", run.id)
    assert message.content == f"{REPORT.headline}\n\n{REPORT.answer}"
    assert message.details == {"result_of": 2, "status": "completed"}

    rejected = repository.create_run("[test] And the year before?", "test-model", analysis_id=analysis.id,
                                     trigger="chat")
    runner.start(rejected.id)
    runner.resume(rejected.id, ApprovalDecision(approved=False))
    last = repository.list_messages(analysis.id)[-1]
    assert last.run_id == rejected.id and "Calculation 3 stopped" in last.content


def test_a_calculation_the_data_cannot_answer_is_answered_in_the_chat(make_runner, repository):
    analysis, first = repository.create_analysis(QUESTION, "test-model", "ecommerce")
    repository.finish_run(first.id, RunStatus.FAILED, error="stopped in test")
    reason = "Customer names are masked, so one customer cannot be found by name."
    runner, _ = make_runner({"OrchestratorDecision": [OrchestratorDecision(answerable=False, reason=reason)]})
    run = repository.create_run("[test] What did Aysel buy?", "test-model", analysis_id=analysis.id, trigger="chat")

    assert runner.start(run.id).status is RunStatus.FAILED  # the run itself did not answer
    [message] = repository.list_messages(analysis.id)
    assert (message.kind, message.content) == ("answer", reason)  # an answer in the chat, not an error
    assert message.details == {"result_of": 2, "status": "failed", "unanswerable": True}


def test_runs_from_the_brief_post_nothing_in_the_chat(make_runner, repository):
    runner, _ = make_runner(_answers())
    outcome = runner.submit(QUESTION)
    runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert repository.list_messages(repository.get_run(outcome.run_id).analysis_id) == []


def test_relationship_check_of_the_plan_is_the_only_correlation(make_runner, repository):
    plan = OrchestratorDecision(
        answerable=True,
        reason="order_delivery and order_reviews have lateness and review scores per order.",
        plan={
            "objective": "Check whether states with more late deliveries get lower review scores.",
            "steps": [
                {"step_id": 1, "agent": "sql_analysis", "task": "Late rate and average review score per state."},
                {"step_id": 2, "agent": "insight", "task": "Explain the relationship.", "depends_on": [1]},
            ],
            "relationship_checks": [{
                "first_measure": "late delivery rate", "second_measure": "average review score",
                "across": "customer states",
            }],
        },
    )
    sql = SqlProposal(approach="One row per state with both measures.", queries=[{
        "purpose": "Late rate and review score per state", "sql": STATE_REVIEWS_SQL,
        "correlate": [{"first": "late_rate_pct", "second": "avg_review_score"}],
    }])
    report = InsightReport(
        headline="States with more late deliveries get lower reviews.",
        answer="The late rate and the average review score move in opposite directions across states.",
        verified_findings=[{
            "statement": "Late rate and review score are negatively correlated across states.",
            "evidence": ["q1_corr_late_rate_pct_vs_avg_review_score"],
        }],
    )
    runner, llm = make_runner(_answers(sql=[sql], report=report, plan=plan))
    outcome = runner.submit(QUESTION)
    assert "late delivery rate vs average review score" in llm.calls_for("SqlProposal")[0]["user"]
    assert outcome.approval_request["queries"][0]["correlate"] == [{"first": "late_rate_pct", "second": "avg_review_score"}]

    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.status is RunStatus.COMPLETED, outcome.error  # the cited correlation exists
    analysis = _step(repository, outcome.run_id, "sql_analysis").output["payload"]
    correlations = {m["name"]: m["value"] for m in analysis["metrics"] if "_corr_" in m["name"]}
    assert list(correlations) == ["q1_corr_late_rate_pct_vs_avg_review_score"]  # not orders, nobody asked
    assert correlations["q1_corr_late_rate_pct_vs_avg_review_score"] < 0
    assert "late delivery rate vs average review score" in llm.calls_for("InsightReport")[0]["user"]


def test_no_correlation_without_a_relationship_check(make_runner, repository):
    runner, llm = make_runner(_answers())
    outcome = runner.resume(runner.submit(QUESTION).run_id, ApprovalDecision(approved=True))
    analysis = _step(repository, outcome.run_id, "sql_analysis").output["payload"]
    assert not [m for m in analysis["metrics"] if "_corr_" in m["name"]]
    assert "Relationship checks: none" in llm.calls_for("InsightReport")[0]["user"]


def test_rejection_with_feedback_writes_new_sql(make_runner, repository):
    better = SqlProposal(
        approach="Only the trend.", queries=[{"purpose": "Monthly late delivery rate", "sql": MONTHLY_SQL}]
    )
    runner, llm = make_runner(_answers(sql=[SQL, better]))
    outcome = runner.submit(QUESTION)
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=False, feedback="Only the monthly trend."))

    assert outcome.status is RunStatus.AWAITING_APPROVAL
    assert outcome.approval_request["attempt"] == 2 and len(outcome.approval_request["queries"]) == 1
    second_prompt = llm.calls_for("SqlProposal")[1]["user"]
    assert "The reviewer rejected the SQL: Only the monthly trend." in second_prompt
    assert "Late orders by customer state" in second_prompt  # the previous SQL is shown to the LLM

    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.status is RunStatus.COMPLETED
    assert [s.node_id for s in repository.list_steps(outcome.run_id)] == [
        "orchestrator", "excel", "sql_analysis", "data_quality", "insight"]


def test_rejection_without_feedback_ends_the_run(make_runner, repository):
    runner, llm = make_runner(_answers())
    outcome = runner.submit(QUESTION)
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=False))

    assert outcome.status is RunStatus.REJECTED and outcome.error == "The reviewer rejected the SQL."
    steps = repository.list_steps(outcome.run_id)
    assert [(s.node_id, s.status) for s in steps] == [
        ("orchestrator", StepStatus.COMPLETED), ("excel", StepStatus.SKIPPED), ("sql_analysis", StepStatus.REJECTED),
        ("data_quality", StepStatus.SKIPPED), ("insight", StepStatus.SKIPPED),  # the run ended before them
    ]
    assert llm.calls_for("InsightReport") == []
    assert ("node_failed", "sql_analysis") in _events(repository, outcome.run_id)
    with pytest.raises(RunNotResumableError):
        runner.resume(outcome.run_id, ApprovalDecision(approved=True))


def test_guard_errors_go_back_to_the_llm_before_review(make_runner):
    bad = SqlProposal(approach="Raw table.", queries=[{"purpose": "Orders", "sql": "SELECT * FROM olist.orders"}])
    runner, llm = make_runner(_answers(sql=[bad, SQL]))
    outcome = runner.submit(QUESTION)

    assert outcome.status is RunStatus.AWAITING_APPROVAL and outcome.approval_request["attempt"] == 2
    assert "refused by the SQL guard" in llm.calls_for("SqlProposal")[1]["user"]
    assert runner.resume(outcome.run_id, ApprovalDecision(approved=True)).status is RunStatus.COMPLETED


def test_database_error_after_approval_asks_for_new_sql(make_runner):
    broken = SqlProposal(approach="Typo.", queries=[
        {"purpose": "Monthly late delivery rate", "sql": "SELECT no_such_column FROM analytics.order_delivery"},
    ])
    runner, llm = make_runner(_answers(sql=[broken, SQL]))
    outcome = runner.submit(QUESTION)
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.AWAITING_APPROVAL and outcome.approval_request["attempt"] == 2
    assert "failed in the database" in llm.calls_for("SqlProposal")[1]["user"]


def test_too_many_attempts_fail_the_run(make_runner, repository):
    bad = SqlProposal(approach="Raw table.", queries=[{"purpose": "Orders", "sql": "DELETE FROM analytics.orders"}])
    runner, llm = make_runner(_answers(sql=[bad, bad]), sql_max_attempts=2)
    outcome = runner.submit(QUESTION)

    assert outcome.status is RunStatus.FAILED and "No valid SQL after 2 attempts" in outcome.error
    assert len(llm.calls_for("SqlProposal")) == 2
    statuses = {s.node_id: s.status for s in repository.list_steps(outcome.run_id)}
    assert statuses["sql_analysis"] is StepStatus.FAILED and statuses["insight"] is StepStatus.SKIPPED


def test_unanswerable_question_stops_at_the_orchestrator(make_runner, repository):
    no = OrchestratorDecision(answerable=False, reason="There is no weather data.")
    runner, _ = make_runner(_answers(plan=no))
    outcome = runner.submit("[test] What will the weather be tomorrow?")

    assert outcome.status is RunStatus.FAILED and outcome.error == "There is no weather data."
    assert [(s.node_id, s.status) for s in repository.list_steps(outcome.run_id)] == [
        ("orchestrator", StepStatus.FAILED), ("excel", StepStatus.SKIPPED), ("sql_analysis", StepStatus.SKIPPED),
        ("data_quality", StepStatus.SKIPPED), ("insight", StepStatus.SKIPPED),
    ]


def test_agent_crash_becomes_a_failed_step(make_runner, repository, caplog):
    runner, _ = make_runner({"OrchestratorDecision": [RuntimeError("boom at /srv/secret/path")]})
    outcome = runner.submit(QUESTION)

    # Users get a reference, not the exception; the log has both.
    match = re.fullmatch(r"The agent stopped because of an internal error \(ref ([0-9a-f]{8})\)\.", outcome.error or "")
    assert outcome.status is RunStatus.FAILED and match
    logged = [r for r in caplog.records if f"[ref {match[1]}]" in r.getMessage()]
    assert logged and "boom at /srv/secret/path" in str(logged[0].exc_info[1])
    assert "boom" not in str([e.payload for e in repository.list_events(outcome.run_id)])
    step = repository.list_steps(outcome.run_id)[0]
    assert step.status is StepStatus.FAILED and step.output["status"] == "failed"


def test_unsupported_evidence_needs_review(make_runner, repository):
    loose = InsightReport.model_validate({**REPORT.model_dump(), "verified_findings": [
        {"statement": "Late rate tripled.", "evidence": ["late_rate_tripled_metric"]},
    ]})
    runner, _ = make_runner(_answers(report=loose))
    outcome = runner.submit(QUESTION)
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.NEEDS_REVIEW
    assert "do not match any metric" in outcome.error
    assert repository.list_steps(outcome.run_id)[-1].status is StepStatus.NEEDS_REVIEW
    assert repository.get_run(outcome.run_id).final_result is not None


def test_budget_error_fails_the_run_cleanly(make_runner):
    from app.llm import BudgetExceededError

    limit = BudgetExceededError("Daily token limit of 10 tokens is reached.")
    runner, _ = make_runner({"OrchestratorDecision": [limit]})
    outcome = runner.submit(QUESTION)
    assert outcome.status is RunStatus.FAILED and outcome.error == "Daily token limit of 10 tokens is reached."


def test_daily_token_usage_is_read_from_history(repository):
    assert repository.tokens_used_today() >= 0


def test_checkpoints_load_without_unregistered_types(make_runner, caplog):
    runner, _ = make_runner(_answers())
    outcome = runner.submit(QUESTION)
    with caplog.at_level("WARNING", logger="langgraph"):
        assert runner.resume(outcome.run_id, ApprovalDecision(approved=True)).status is RunStatus.COMPLETED
    assert not [r for r in caplog.records if "unregistered type" in r.getMessage()]


def test_model_without_a_price_gets_no_cost_estimate(make_runner, repository):
    runner, _ = make_runner(_answers(), llm_model="model-without-price", llm_allowed_models=[])
    outcome = runner.resume(runner.submit(QUESTION).run_id, ApprovalDecision(approved=True))
    run = repository.get_run(outcome.run_id)
    assert run.status is RunStatus.COMPLETED and run.total_tokens > 0
    assert run.cost_estimate_usd is None


def test_public_errors_keep_user_messages_and_hide_internals():
    from app.datasource import QueryTimeoutError
    from app.workflow.graph import public_error

    hidden = public_error("sql_analysis", DataSourceConnectionError("Cannot connect: aws-0-eu-west-1.pooler:5432"))
    assert re.fullmatch(r"The analytics database is not reachable \(ref [0-9a-f]{8}\)\.", hidden)
    shown = "The query took too long and was cancelled by the timeout."
    assert public_error("sql_analysis", QueryTimeoutError(shown)) == shown


def _report_quoting_the_peak(offset: float):
    """An InsightReport whose finding quotes the real peak late rate (+ offset), read from the prompt."""
    def answer(prompt: str) -> InsightReport:
        results = json.loads(prompt.split("Analysis results (JSON):\n", 1)[1].split("\n\nData quality", 1)[0])
        peak = next(m["value"] for m in results["metrics"] if m["name"] == "q1_late_rate_pct_peak")
        return InsightReport.model_validate({**REPORT.model_dump(), "verified_findings": [{
            "statement": f"The late delivery rate peaked at {peak + offset:.1f}%.",
            "evidence": ["q1_late_rate_pct_peak"],
        }]})
    return answer


def test_numbers_in_findings_are_checked_against_the_evidence(make_runner, repository):
    runner, _ = make_runner(_answers(report=_report_quoting_the_peak(0)))
    outcome = runner.resume(runner.submit(QUESTION).run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.COMPLETED, outcome.error
    check = repository.list_steps(outcome.run_id)[-1].output["finding_checks"][0]
    assert check["finding"] == 0 and len(check["checked"]) == 1 and check["unmatched"] == []


def test_a_number_not_in_the_evidence_needs_review(make_runner, repository):
    runner, _ = make_runner(_answers(report=_report_quoting_the_peak(+4.0)))
    outcome = runner.resume(runner.submit(QUESTION).run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.NEEDS_REVIEW
    assert "1 numbers in verified findings are not in the analysis results" in outcome.error
    insight = repository.list_steps(outcome.run_id)[-1]
    assert insight.status is StepStatus.NEEDS_REVIEW and len(insight.output["finding_checks"][0]["unmatched"]) == 1
    warnings = [e.payload for e in repository.list_events(outcome.run_id)
                if e.event_type == "log" and e.payload["level"] == "warning"]
    assert any("not in the analysis results" in w["message"] for w in warnings)


# -- M1: route, Data Quality Agent, "I can't do this" log ----------------------------------


def test_plan_decides_the_route_and_data_quality_runs_after_the_data():
    from app.agents.orchestrator import route_for
    from app.models.agent_outputs import AnalysisPlan
    from app.models.enums import NodeId

    assert route_for(AnalysisPlan.model_validate(PLAN.plan.model_dump())) == [
        NodeId.ORCHESTRATOR, NodeId.SQL_ANALYSIS, NodeId.DATA_QUALITY, NodeId.INSIGHT]


def test_a_route_must_follow_the_edges():
    from app.workflow.definition import WORKFLOW
    from app.workflow.graph import check_route

    check_route(["orchestrator", "sql_analysis", "data_quality", "insight"], WORKFLOW)
    check_route(["excel", "orchestrator", "sql_analysis", "data_quality", "insight"], WORKFLOW)
    with pytest.raises(ValueError, match="does not start at one of excel, orchestrator"):
        check_route(["sql_analysis", "insight"], WORKFLOW)
    with pytest.raises(ValueError, match="no edge from orchestrator to insight"):
        check_route(["orchestrator", "insight"], WORKFLOW)


def test_quality_report_reaches_the_insight_agent(make_runner, repository):
    runner, llm = make_runner(_answers())
    outcome = runner.resume(runner.submit(QUESTION).run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.COMPLETED, outcome.error
    quality = next(s for s in repository.list_steps(outcome.run_id) if s.node_id == "data_quality")
    checks = {c["name"]: c for c in quality.output["payload"]["checks"]}
    assert checks["row_limit"]["status"] == "pass"
    assert checks["delivered_without_delivery_date"]["status"] == "warning"  # e-commerce template check
    assert quality.input["views_read"] == ["order_delivery"]
    prompt = llm.calls_for("InsightReport")[0]["user"]
    assert "Data quality (" in prompt and "delivered without a delivery date" in prompt


def test_a_failed_quality_check_needs_review(make_runner, repository):
    empty = "SELECT customer_state, count(*) AS orders FROM analytics.order_delivery " \
            "WHERE customer_state = 'XX' GROUP BY customer_state"
    sql = SqlProposal(approach="One query.", queries=[{"purpose": "Nothing", "sql": empty}])
    runner, _ = make_runner(_answers(sql=[sql]))
    outcome = runner.resume(runner.submit(QUESTION).run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.NEEDS_REVIEW
    assert "1 data quality checks failed" in outcome.error
    statuses = {s.node_id: s.status for s in repository.list_steps(outcome.run_id)}
    assert statuses["data_quality"] is StepStatus.NEEDS_REVIEW  # reported, and the answer still came


def test_what_cannot_be_done_is_logged_and_told(make_runner, repository):
    from app.models.agent_outputs import CapabilityGap

    partial = PLAN.model_copy(update={"cannot_do": [CapabilityGap(
        request="Forecast next month's late rate", kind="capability", reason="No forecasting tool yet.")]})
    runner, llm = make_runner(_answers(plan=partial))
    outcome = runner.resume(runner.submit(QUESTION).run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.COMPLETED, outcome.error
    gaps = [g for g in repository.list_capability_gaps(limit=200) if g.run_id == outcome.run_id]
    assert [(g.node_id, g.kind, g.request) for g in gaps] == [
        ("orchestrator", "capability", "Forecast next month's late rate")]
    assert gaps[0].question == QUESTION and gaps[0].dataset == "ecommerce"
    prompt = llm.calls_for("InsightReport")[0]["user"]
    assert "Not possible in this run:\n- Forecast next month's late rate: No forecasting tool yet." in prompt


def test_a_refused_question_is_in_the_log(make_runner, repository):
    no = OrchestratorDecision(answerable=False, reason="There is no weather data.")
    runner, _ = make_runner(_answers(plan=no))
    outcome = runner.submit("[test] What will the weather be tomorrow?")

    [gap] = [g for g in repository.list_capability_gaps(limit=200) if g.run_id == outcome.run_id]
    assert gap.kind == "data" and gap.request == "[test] What will the weather be tomorrow?"
    assert gap.reason == "There is no weather data."
    skipped = [e for e in repository.list_events(outcome.run_id) if e.event_type == "node_skipped"]
    assert [e.node_id for e in skipped] == ["excel", "sql_analysis", "data_quality", "insight"]
    assert skipped[1].payload == {"label": "SQL & Data Analysis Agent", "status": "skipped",
                                  "summary": "The run ended before this step."}
