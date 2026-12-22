"""Continuing a run at the step that did not finish: the finished steps are reused, not run again."""

import psycopg
import pytest
from test_checkpoints import _checkpoint_rows, _plain, start_process  # noqa: F401 (fixture)
from test_workflow import PLAN, QUESTION, REPORT, SQL

from app.agents import ApprovalDecision
from app.chat import AnalystChat, RetryNotPossibleError
from app.llm import LlmError
from app.models.enums import RunStatus, StepStatus
from app.workflow.runner import RunNotResumableError

APPROVE = ApprovalDecision(approved=True)
BUSY = LlmError("test-model: too many requests in one minute (429).")


def answers(plan=(PLAN,), sql=(SQL,), report=(REPORT,)):
    return {"OrchestratorDecision": list(plan), "SqlProposal": list(sql), "InsightReport": list(report)}


@pytest.fixture
def chat_for(db_settings, repository, datasets):
    def make(runner):
        started = []
        chat = AnalystChat(db_settings, repository, datasets, start_run=started.append, progress=runner)
        return chat, started

    return make


def last_event(repository, run_id):
    return repository.list_events(run_id)[-1].payload


def test_a_run_that_failed_at_the_insight_continues_there(start_process, chat_for, repository, db_settings):  # noqa: F811
    runner, _ = start_process(answers(report=[BUSY]))
    first = runner.submit(QUESTION)
    failed = runner.resume(first.run_id, APPROVE)
    assert failed.status is RunStatus.FAILED
    assert last_event(repository, first.run_id)["continue_from"] == "insight"

    # Another process, much later: only the report is written, no plan, no SQL.
    second, llm = start_process(answers(plan=[], sql=[]))
    chat, started = chat_for(second)
    run = chat.retry_run(first.run_id, from_failed_step=True)
    assert started == [run.id]
    outcome = second.start(run.id)
    assert outcome.status is RunStatus.COMPLETED, outcome.error
    assert [call["schema"] for call in llm.calls] == ["InsightReport"]

    old = {s.node_id: s for s in repository.list_steps(first.run_id)}
    new = {s.node_id: s for s in repository.list_steps(run.id)}
    assert {n: s.status for n, s in new.items()} == {
        "orchestrator": StepStatus.COMPLETED, "sql_analysis": StepStatus.COMPLETED,
        "data_quality": old["data_quality"].status, "insight": StepStatus.COMPLETED, "excel": StepStatus.SKIPPED,
    }
    for node in ("orchestrator", "sql_analysis", "data_quality"):
        assert new[node].output == old[node].output and new[node].prompt_tokens == 0
    assert repository.get_run(run.id).total_tokens == 120  # one call; the source run paid for the others

    events = [e for e in repository.list_events(run.id) if e.event_type != "log"]
    assert [(e.event_type, e.node_id) for e in events] == [
        ("run_started", None),
        ("node_completed", "orchestrator"), ("data_passed", "orchestrator"),
        ("node_completed", "sql_analysis"), ("data_passed", "sql_analysis"),
        ("node_completed", "data_quality"), ("data_passed", "data_quality"),
        ("node_skipped", "excel"),
        ("node_started", "insight"), ("node_completed", "insight"), ("run_completed", None),
    ]
    reused = events[3].payload
    assert reused["reused_from"] == 1 and reused["approved"] and reused["input"]
    # Both are over or replaced: no progress is kept.
    assert _checkpoint_rows(db_settings, first.run_id) == _checkpoint_rows(db_settings, run.id) == 0


def test_a_stopped_sql_review_continues_with_the_plan_and_new_sql(start_process, chat_for, repository):  # noqa: F811
    runner, llm = start_process(answers(sql=[SQL, SQL]))
    first = runner.submit(QUESTION)
    runner.cancel(first.run_id)
    assert last_event(repository, first.run_id)["continue_from"] == "sql_analysis"
    chat, _ = chat_for(runner)
    run = chat.retry_run(first.run_id, from_failed_step=True)
    paused = runner.start(run.id)
    assert paused.status is RunStatus.AWAITING_APPROVAL  # new SQL is always reviewed
    assert paused.approval_request["kind"] == "sql_approval" and paused.approval_request["attempt"] == 1
    assert len(llm.calls_for("OrchestratorDecision")) == 1
    assert runner.resume(run.id, APPROVE).status is RunStatus.COMPLETED


def test_continuing_can_fail_and_continue_again(start_process, chat_for, repository, db_settings):  # noqa: F811
    runner, llm = start_process(answers(report=[BUSY, BUSY, REPORT]))
    run_id = runner.submit(QUESTION).run_id
    runner.resume(run_id, APPROVE)
    chat, _ = chat_for(runner)
    for expected in (RunStatus.FAILED, RunStatus.COMPLETED):
        source, run_id = run_id, chat.retry_run(run_id, from_failed_step=True).id
        assert runner.start(run_id).status is expected
        assert _checkpoint_rows(db_settings, source) == 0
    assert len(llm.calls_for("SqlProposal")) == 1
    review = [e.payload["approved"] for e in repository.list_events(run_id) if e.payload.get("reused_from")]
    assert review == [False, True, False]  # the approval of the first run is passed on


def test_nothing_to_continue(start_process, chat_for, repository, db_settings):  # noqa: F811
    runner, _ = start_process(answers(plan=[BUSY, PLAN], sql=[SQL]))
    failed = runner.submit(QUESTION)  # the first step failed: running it again is the same
    assert last_event(repository, failed.run_id)["continue_from"] is None
    assert _checkpoint_rows(db_settings, failed.run_id) == 0
    chat, started = chat_for(runner)
    with pytest.raises(RetryNotPossibleError):
        chat.retry_run(failed.run_id, from_failed_step=True)
    with pytest.raises(RunNotResumableError):
        runner.copy_progress(failed.run_id, failed.run_id)
    assert started == [] and len(repository.list_analysis_runs(repository.get_run(failed.run_id).analysis_id)) == 1


def test_a_new_try_from_the_start_drops_the_kept_progress(start_process, chat_for, repository, db_settings):  # noqa: F811
    runner, _ = start_process(answers(plan=[PLAN, PLAN], sql=[SQL, SQL]))
    first = runner.submit(QUESTION)
    runner.cancel(first.run_id)
    assert _checkpoint_rows(db_settings, first.run_id) > 0
    chat, _ = chat_for(runner)
    run = chat.retry_run(first.run_id)
    assert runner.start(run.id).status is RunStatus.AWAITING_APPROVAL
    assert _checkpoint_rows(db_settings, first.run_id) == 0
    runner.cancel(run.id)
    with pytest.raises(RetryNotPossibleError):
        chat.retry_run(first.run_id, from_failed_step=True)


def test_a_queued_continuation_that_is_stopped_can_continue_later(start_process, chat_for, repository):  # noqa: F811
    runner, _ = start_process(answers(report=[BUSY, REPORT]))
    first = runner.submit(QUESTION).run_id
    runner.resume(first, APPROVE)
    chat, _ = chat_for(runner)
    queued = chat.retry_run(first, from_failed_step=True)
    runner.cancel(queued.id)
    assert last_event(repository, queued.id)["continue_from"] is None
    assert chat.retry_run(first, from_failed_step=True)  # the progress of the first run is still there


def test_old_progress_is_deleted_at_startup(start_process, repository, db_settings):  # noqa: F811
    runner, _ = start_process(answers(sql=[SQL]))
    first = runner.submit(QUESTION).run_id
    runner.cancel(first)
    runner.recover_interrupted_runs()
    assert _checkpoint_rows(db_settings, first) > 0
    with psycopg.connect(_plain(db_settings.app_database_url.get_secret_value())) as conn:
        conn.execute("UPDATE app.runs SET finished_at = now() - interval '15 days' WHERE id = %s", [first])
    runner.recover_interrupted_runs()
    assert _checkpoint_rows(db_settings, first) == 0


def test_an_interrupted_run_continues_after_the_restart(start_process, chat_for, repository):  # noqa: F811
    class Killed(BaseException):
        """The process stops in the middle of a step."""

    def die(prompt):
        raise Killed

    runner, _ = start_process(answers(report=[die]))
    first = runner.submit(QUESTION).run_id
    with pytest.raises(Killed):
        runner.resume(first, APPROVE)
    second, _ = start_process(answers(plan=[], sql=[]))
    assert first in second.recover_interrupted_runs()
    assert last_event(repository, first)["continue_from"] == "insight"
    chat, _ = chat_for(second)
    assert second.start(chat.retry_run(first, from_failed_step=True).id).status is RunStatus.COMPLETED
