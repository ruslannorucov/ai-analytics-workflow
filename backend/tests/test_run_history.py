"""Integration tests: run history in the app schema, written as app_writer.

Test runs stay in app.runs (app_writer cannot delete history); their questions
start with "[test]".
"""

import uuid

import pytest
from sqlalchemy import text

from app.history import RunHistoryError, RunNotFoundError, RunStillActiveError
from app.models.agent_outputs import OrchestratorOutput
from app.models.agent_outputs import UNANSWERABLE
from app.models.enums import NodeId, RunStatus, StepStatus

PLAN_OUTPUT = OrchestratorOutput(
    status="completed",
    summary="Plan with one step.",
    next_action="continue",
    payload={"objective": "Late deliveries", "steps": [{"step_id": 1, "agent": "sql_analysis", "task": "Rate"}]},
)


@pytest.fixture
def run(repository):
    return repository.create_run("[test] Why did delivery delays increase?", "test-model", "ecommerce")


def test_new_run_is_pending(repository, run):
    assert run.status is RunStatus.PENDING
    assert run.started_at is None and run.total_tokens == 0
    assert repository.get_run(run.id) == run
    assert run.id in [r.id for r in repository.list_runs(limit=5)]


def test_full_run_lifecycle(repository, run):
    started = repository.start_run(run.id)
    assert started.status is RunStatus.RUNNING and started.started_at is not None

    step = repository.start_step(run.id, NodeId.ORCHESTRATOR, input={"question": run.question})
    assert (step.attempt, step.status) == (1, StepStatus.RUNNING)
    done = repository.finish_step(
        step.id, StepStatus.COMPLETED, output=PLAN_OUTPUT, prompt_tokens=120, completion_tokens=30
    )
    assert done.status is StepStatus.COMPLETED and done.duration_ms >= 0
    assert done.output["payload"]["steps"][0]["agent"] == "sql_analysis"

    sql_step = repository.start_step(run.id, NodeId.SQL_ANALYSIS)
    repository.set_step_status(sql_step.id, StepStatus.AWAITING_APPROVAL)
    repository.set_run_status(run.id, RunStatus.AWAITING_APPROVAL)
    repository.finish_step(sql_step.id, StepStatus.REJECTED, error="Rejected by the user", prompt_tokens=50)
    retry = repository.start_step(run.id, NodeId.SQL_ANALYSIS)
    assert retry.attempt == 2

    finished = repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")
    assert finished.status is RunStatus.FAILED
    assert (finished.prompt_tokens, finished.completion_tokens, finished.total_tokens) == (170, 30, 200)
    assert finished.duration_ms >= 0
    assert [s.node_id for s in repository.list_steps(run.id)] == ["orchestrator", "sql_analysis", "sql_analysis"]


def test_finished_run_cannot_change(repository, run):
    repository.start_run(run.id)
    repository.finish_run(run.id, RunStatus.COMPLETED, final_result={"headline": "ok"})
    with pytest.raises(RunNotFoundError):
        repository.finish_run(run.id, RunStatus.FAILED, error="late")
    with pytest.raises(RunNotFoundError):
        repository.set_run_status(run.id, RunStatus.RUNNING)
    assert repository.get_run(run.id).final_result == {"headline": "ok"}


def test_finished_step_cannot_change(repository, run):
    step = repository.start_step(run.id, NodeId.INSIGHT)
    repository.finish_step(step.id, StepStatus.SKIPPED)
    with pytest.raises(RunNotFoundError):
        repository.finish_step(step.id, StepStatus.COMPLETED)


def test_status_methods_refuse_wrong_kind_of_status(repository, run):
    with pytest.raises(ValueError):
        repository.finish_run(run.id, RunStatus.RUNNING)
    with pytest.raises(ValueError):
        repository.set_run_status(run.id, RunStatus.COMPLETED)
    with pytest.raises(ValueError):
        repository.finish_step(1, StepStatus.RUNNING)


def test_events_are_numbered_in_order(repository, run):
    repository.append_event(run.id, "run_started")
    repository.append_event(run.id, "node_started", NodeId.ORCHESTRATOR, {"attempt": 1})
    repository.append_event(run.id, "node_completed", NodeId.ORCHESTRATOR, PLAN_OUTPUT)
    events = repository.list_events(run.id)
    assert [(e.seq, e.event_type) for e in events] == [(1, "run_started"), (2, "node_started"), (3, "node_completed")]
    assert events[0].payload == {}
    assert [e.seq for e in repository.list_events(run.id, after_seq=2)] == [3]


def test_unknown_run(repository):
    missing = uuid.uuid4()
    assert repository.get_run(missing) is None
    with pytest.raises(RunNotFoundError):
        repository.start_run(missing)
    with pytest.raises(RunNotFoundError):
        repository.append_event(missing, "run_started")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM analytics.orders LIMIT 1",  # company data: agents only
        "SELECT * FROM olist.orders LIMIT 1",  # raw tables: admin only
        "DELETE FROM app.runs",  # history cannot be deleted
        "DROP TABLE app.run_events",
    ],
)
def test_app_writer_role_is_limited(repository, sql):
    with pytest.raises(RunHistoryError, match="permission denied|must be owner"):
        with repository._transaction() as conn:
            conn.execute(text(sql))


def test_hidden_run_leaves_the_history_but_still_counts(repository, run):
    repository.start_run(run.id)
    with pytest.raises(RunStillActiveError):
        repository.hide_run(run.id)  # a run that is still working stays visible

    step = repository.start_step(run.id, NodeId.ORCHESTRATOR)
    repository.finish_step(step.id, StepStatus.COMPLETED, output=PLAN_OUTPUT, prompt_tokens=40, completion_tokens=2)
    repository.finish_run(run.id, RunStatus.COMPLETED, final_result={"headline": "ok"})
    tokens_before = repository.tokens_used_today()

    repository.hide_run(run.id)
    assert repository.get_run(run.id) is None
    assert run.id not in [r.id for r in repository.list_runs(limit=100)]
    assert repository.tokens_used_today() == tokens_before  # hiding does not refill the daily budget
    with pytest.raises(RunNotFoundError):
        repository.hide_run(run.id)  # already gone
    with pytest.raises(RunNotFoundError):
        repository.hide_run(uuid.uuid4())


def test_analysis_with_runs_in_order(repository):
    analysis, first = repository.create_analysis("  [test] Why did   Khatai sales drop?", "test-model", dataset="restaurant")
    assert analysis.title == "[test] Why did Khatai sales drop?"  # whitespace folded for the list
    assert analysis.kind == "analysis" and analysis.dataset == "restaurant"
    assert (first.analysis_id, first.seq, first.trigger, first.dataset) == (analysis.id, 1, "initial", "restaurant")
    assert first.question == analysis.brief

    second = repository.create_run("[test] And in Azerbaijani?", "test-model", analysis_id=analysis.id, trigger="chat")
    assert (second.seq, second.trigger, second.dataset) == (2, "chat", "restaurant")  # dataset of the analysis
    assert [r.id for r in repository.list_analysis_runs(analysis.id)] == [first.id, second.id]
    assert repository.get_analysis(analysis.id) == analysis

    [summary] = [a for a in repository.list_analyses(limit=100) if a.id == analysis.id]
    assert summary.run_count == 2 and summary.status is RunStatus.PENDING
    assert summary.updated_at == second.created_at

    with pytest.raises(RunNotFoundError):
        repository.create_run("[test] Orphan", "test-model", analysis_id=uuid.uuid4())


def test_an_analysis_is_shown_by_its_main_result(repository):
    analysis, main = repository.create_analysis("[test] Main result", "test-model", "ecommerce")

    def shown():
        [item] = [a for a in repository.list_analyses(limit=100) if a.id == analysis.id]
        return item.status.value, item.not_possible, item.last_problem

    def chat_run(status, summary=None):
        run = repository.create_run("[test] More", "test-model", analysis_id=analysis.id, trigger="chat")
        if summary:
            step = repository.start_step(run.id, NodeId.ORCHESTRATOR)
            repository.finish_step(step.id, StepStatus.FAILED, output={"summary": summary})
        repository.finish_run(run.id, status)

    repository.finish_run(main.id, RunStatus.FAILED, error="stopped in test")
    assert shown() == ("failed", False, None)
    again = repository.create_run("[test] Main result", "test-model", analysis_id=analysis.id)
    assert shown() == ("pending", False, None)  # a run that works comes first
    repository.finish_run(again.id, RunStatus.NEEDS_REVIEW)
    assert shown() == ("needs_review", False, None)
    chat_run(RunStatus.CANCELLED)
    assert shown() == ("needs_review", False, "cancelled")
    chat_run(RunStatus.FAILED, UNANSWERABLE)
    assert shown() == ("needs_review", False, "not_possible")
    chat_run(RunStatus.COMPLETED)
    assert shown() == ("needs_review", False, None)


def test_an_analysis_the_data_cannot_answer_is_not_possible(repository, run):
    step = repository.start_step(run.id, NodeId.ORCHESTRATOR)
    repository.finish_step(step.id, StepStatus.FAILED, output={"summary": UNANSWERABLE})
    repository.finish_run(run.id, RunStatus.FAILED, error="No weather data.")
    [item] = [a for a in repository.list_analyses(limit=100) if a.id == run.analysis_id]
    assert item.status is RunStatus.FAILED and item.not_possible and item.last_problem is None


def test_run_without_analysis_gets_one(repository, run):
    analysis = repository.get_analysis(run.analysis_id)
    assert analysis is not None and analysis.brief == run.question and run.seq == 1


def test_hidden_analysis_hides_its_runs(repository):
    analysis, first = repository.create_analysis("[test] Monthly sales", "test-model", "ecommerce")
    with pytest.raises(RunStillActiveError):
        repository.hide_analysis(analysis.id)
    repository.finish_run(first.id, RunStatus.FAILED, error="stopped in test")

    repository.hide_analysis(analysis.id)
    assert repository.get_analysis(analysis.id) is None and repository.get_run(first.id) is None
    assert analysis.id not in [a.id for a in repository.list_analyses(limit=100)]
    with pytest.raises(RunNotFoundError):
        repository.hide_analysis(analysis.id)


def test_hiding_the_last_run_hides_the_analysis(repository, run):
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")
    repository.hide_run(run.id)
    assert repository.get_analysis(run.analysis_id) is None


def test_analysis_chat_messages(repository, run):
    analysis_id = run.analysis_id
    first = repository.add_message(analysis_id, "user", "question", "When?")
    second = repository.add_message(analysis_id, "assistant", "calculation", "Calculating.", run_id=run.id,
                                    details={"task": "Monthly sales"}, model="test-model", tokens=(100, 20))
    third = repository.add_message(analysis_id, "assistant", "answer", "In March.")
    assert [m.seq for m in (first, second, third)] == [1, 2, 3]
    assert (second.run_id, second.details, second.total_tokens) == (run.id, {"task": "Monthly sales"}, 120)
    assert [m.id for m in repository.list_messages(analysis_id)] == [first.id, second.id, third.id]
    assert [m.id for m in repository.list_messages(analysis_id, limit=2)] == [second.id, third.id]  # the last two
    with pytest.raises(RunNotFoundError):
        repository.add_message(uuid.uuid4(), "user", "question", "Hello?")
