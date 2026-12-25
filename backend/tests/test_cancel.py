"""Stopping a run: while it is queued, waits for approval, asks the LLM or runs SQL.

Real threads, the real database and the real SSE stream; only the LLM is fake.
"""

import threading
import time
import uuid

import pandas as pd
import pytest
from fakes import FakeLlm
from fastapi.testclient import TestClient
from test_live_runs import sse_events, wait_for_status
from test_workflow import PLAN, QUESTION, REPORT, SQL

from app.agents import ApprovalDecision
from app.api.deps import get_run_executor
from app.cancellation import CancelToken, RunCancelledError
from app.datasource import create_data_source
from app.datasource.duckdb import DuckDbDataSource
from app.main import create_app
from app.models.enums import RunStatus, StepStatus
from app.uploads.store import SCHEMA, prepare_upload, unpack
from app.workflow.executor import RunExecutor
from app.workflow.runner import RunNotCancellableError, RunNotResumableError, WorkflowRunner

# About 10 billion row pairs: far longer than any test waits, so only the stop can end it.
SLOW_SQL = "SELECT count(*) AS n FROM analytics.order_items a CROSS JOIN analytics.order_items b"
SLOW = SQL.model_copy(update={"queries": [SQL.queries[0].model_copy(update={"sql": SLOW_SQL})]})


class Gate:
    """An LLM answer that waits: the test knows when the call started and says when it returns."""

    def __init__(self, answer):
        self.answer, self.started, self.release = answer, threading.Event(), threading.Event()

    def __call__(self, prompt):
        self.started.set()
        assert self.release.wait(10)
        return self.answer


def answers(plan=PLAN, sql=SQL, report=REPORT):
    return {"OrchestratorDecision": [plan], "SqlProposal": [sql], "InsightReport": [report]}


@pytest.fixture
def make_runner(db_settings, datasets, repository):
    def make(llm_answers) -> WorkflowRunner:
        return WorkflowRunner(db_settings, datasets, repository, llm_factory=lambda *args: FakeLlm(llm_answers))

    return make


def in_thread(work, *args):
    results = []
    thread = threading.Thread(target=lambda: results.append(work(*args)))
    thread.start()
    return thread, results


def events_of(repository, run_id):
    return [(e.event_type, e.node_id) for e in repository.list_events(run_id) if e.event_type != "log"]


def test_a_queued_run_never_starts(make_runner, repository):
    runner = make_runner({})
    run = repository.create_run(QUESTION, "test-model", "ecommerce")
    runner.cancel(run.id)
    assert repository.get_run(run.id).status is RunStatus.CANCELLED
    assert runner.start(run.id).status is RunStatus.CANCELLED  # its worker gets to it later: nothing happens
    assert events_of(repository, run.id) == [("run_completed", None)]


def test_a_run_waiting_for_approval_stops_at_once(make_runner, repository):
    runner = make_runner(answers())
    run_id = runner.submit(QUESTION).run_id
    runner.cancel(run_id)

    run = repository.get_run(run_id)
    assert run.status is RunStatus.CANCELLED and run.total_tokens == 240  # both LLM calls count
    assert [(s.node_id, s.status) for s in repository.list_steps(run_id)] == [
        ("orchestrator", StepStatus.COMPLETED), ("excel", StepStatus.SKIPPED), ("sql_analysis", StepStatus.CANCELLED),
        ("data_quality", StepStatus.SKIPPED), ("insight", StepStatus.SKIPPED),
    ]
    events = repository.list_events(run_id)
    stopped = next(e for e in events if e.event_type == "node_failed")
    assert stopped.node_id == "sql_analysis" and stopped.payload["status"] == "cancelled"
    assert events[-1].payload["status"] == "cancelled"
    with pytest.raises(RunNotResumableError):
        runner.resume(run_id, ApprovalDecision(approved=True))
    with pytest.raises(RunNotCancellableError):
        runner.cancel(run_id)


def test_a_paused_run_from_before_a_restart_can_be_stopped(make_runner, repository):
    run_id = make_runner(answers()).submit(QUESTION).run_id
    make_runner({}).cancel(run_id)  # a new process: nothing about this run in its memory
    run = repository.get_run(run_id)
    assert run.status is RunStatus.CANCELLED and run.total_tokens == 240


def test_a_stop_does_not_wait_for_the_llm(make_runner, repository):
    gate = Gate(PLAN)
    runner = make_runner(answers(plan=gate))
    run = repository.create_run(QUESTION, "gemini-flash-lite-latest", "ecommerce")
    thread, results = in_thread(runner.start, run.id)
    assert gate.started.wait(10)
    started = time.perf_counter()
    runner.cancel(run.id)
    thread.join(5)
    assert results[0].status is RunStatus.CANCELLED and time.perf_counter() - started < 1
    stopped = repository.get_run(run.id)
    assert stopped.status is RunStatus.CANCELLED and stopped.total_tokens == 0  # the call is still in flight
    events = [
        ("run_started", None), ("node_started", "orchestrator"), ("cancel_requested", None),
        ("node_failed", "orchestrator"), ("node_skipped", "excel"), ("node_skipped", "sql_analysis"),
        ("node_skipped", "data_quality"), ("node_skipped", "insight"), ("run_completed", None),
    ]
    assert events_of(repository, run.id) == events
    assert [e.seq for e in repository.list_events(run.id)] == list(range(1, len(repository.list_events(run.id)) + 1))

    # The provider bills the call when it returns, so its tokens and cost are added to the run.
    gate.release.set()
    deadline = time.monotonic() + 5
    while repository.get_run(run.id).total_tokens == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    late = repository.get_run(run.id)
    assert late.total_tokens == 120 and late.cost_estimate_usd > 0
    assert events_of(repository, run.id) == events  # nothing happens in the run any more


def test_a_stop_does_not_wait_for_a_slow_start(db_settings, datasets, repository):
    loading, release = threading.Event(), threading.Event()

    def slow_factory(*args):  # e.g. the provider's library loads for the first time
        loading.set()
        release.wait(10)
        return FakeLlm()

    runner = WorkflowRunner(db_settings, datasets, repository, llm_factory=slow_factory)
    run = repository.create_run(QUESTION, "test-model", "ecommerce")
    thread, results = in_thread(runner.start, run.id)
    assert loading.wait(10)
    runner.cancel(run.id)
    thread.join(5)
    release.set()
    assert results[0].status is RunStatus.CANCELLED
    assert events_of(repository, run.id) == [("run_started", None), ("cancel_requested", None), ("run_completed", None)]


def test_a_database_that_ignores_the_cancel_does_not_hold_the_run():
    token, release = CancelToken(), threading.Event()
    outcome = []

    def stubborn():
        with token.stopping(lambda: time.sleep(1)):  # a cancel request that takes long and does nothing
            release.wait(10)

    def run():
        with pytest.raises(RunCancelledError):
            token.wait_for(stubborn)
        outcome.append(time.perf_counter())

    thread, _ = in_thread(run)
    time.sleep(0.2)
    started = time.perf_counter()
    token.request()
    token.interrupt()
    thread.join(5)
    release.set()
    assert outcome[0] - started < 0.5


def test_a_stop_just_before_the_pause_does_not_ask_for_approval(make_runner, repository):
    runner = make_runner(answers())
    run = repository.create_run(QUESTION, "test-model", "ecommerce")
    invoke = runner.graph.invoke

    def invoke_then_stop(*args, **kwargs):  # the stop arrives when the graph has already paused
        state = invoke(*args, **kwargs)
        runner.cancel(run.id)
        return state

    runner.graph.invoke = invoke_then_stop
    assert runner.start(run.id).status is RunStatus.CANCELLED
    assert "awaiting_approval" not in [e for e, _ in events_of(repository, run.id)]


def test_a_stop_between_the_decision_and_its_worker(make_runner, repository):
    runner = make_runner(answers())
    run_id = runner.submit(QUESTION).run_id
    runner.accept_decision(run_id, ApprovalDecision(approved=True))
    runner.cancel(run_id)
    assert runner.continue_run(run_id).status is RunStatus.CANCELLED


def test_a_stop_interrupts_the_running_sql(make_runner, repository, data_source):
    runner = make_runner(answers(sql=SLOW))
    run_id = runner.submit(QUESTION).run_id
    thread, results = in_thread(runner.resume, run_id, ApprovalDecision(approved=True))
    time.sleep(1)
    assert thread.is_alive() and repository.get_run(run_id).status is RunStatus.RUNNING
    started = time.perf_counter()
    runner.cancel(run_id)
    thread.join(10)
    assert time.perf_counter() - started < 3  # not the 30 s timeout
    assert results[0].status is RunStatus.CANCELLED
    # The shared data source still answers other runs.
    assert data_source.execute_query("SELECT count(*) FROM sellers").rows[0][0] == 3095


def test_a_stop_interrupts_only_its_own_duckdb_query(tmp_path):
    data = prepare_upload("big.csv", pd.DataFrame({"x": range(3000)}).to_csv(index=False).encode()).data
    slow = "SELECT sum(a.x * b.x * c.x) FROM big a, big b, big c"
    with DuckDbDataSource(unpack(data, str(tmp_path)), schema=SCHEMA, timeout_seconds=20) as source:
        token = CancelToken()

        def query():
            with pytest.raises(RunCancelledError):
                source.execute_query(slow, token)
            return True

        thread, results = in_thread(query)
        time.sleep(0.5)
        token.request()
        token.interrupt()
        thread.join(5)
        assert results == [True]
        token.interrupt()  # nothing of this run works any more: other queries are safe
        assert source.execute_query("SELECT count(*) FROM big").rows[0][0] == 3000


def test_a_stopped_postgres_query_raises_and_a_stopped_run_starts_none(db_settings):
    with create_data_source(db_settings.data_source_settings("ecommerce")) as source:
        token = CancelToken()
        token.request()
        with pytest.raises(RunCancelledError):
            source.execute_query("SELECT count(*) FROM sellers", token)


# -- the API ---------------------------------------------------------------------------------

@pytest.fixture
def live(db_settings, datasets, repository):
    settings = db_settings.model_copy(update={"sse_poll_interval_seconds": 0.05})
    queue = []  # the LLM answers of the next runs
    runner = WorkflowRunner(settings, datasets, repository, llm_factory=lambda *args: FakeLlm(queue.pop(0)))
    executor = RunExecutor(runner, max_workers=1)
    app = create_app(settings)
    app.dependency_overrides[get_run_executor] = lambda: executor
    with TestClient(app) as client:
        client.answers = queue
        yield client
    executor.shutdown()


def test_stop_and_run_again_over_the_api(live):
    gate = Gate(PLAN)
    live.answers += [answers(plan=gate), answers()]
    working = live.post("/runs", json={"question": QUESTION}).json()
    assert gate.started.wait(10)
    queued = live.post("/runs", json={"question": QUESTION}).json()  # one worker: this one waits

    assert live.post(f"/runs/{queued['id']}/cancel").json()["status"] == "cancelled"
    answer = live.post(f"/runs/{working['id']}/cancel")
    assert answer.status_code == 202 and answer.json()["status"] == "running"
    with live.stream("GET", f"/runs/{working['id']}/events") as response:
        events = list(sse_events(response.iter_lines()))
    assert "cancel_requested" in [e["event"] for e in events]
    assert events[-1]["data"]["payload"]["status"] == "cancelled"
    assert live.post(f"/runs/{working['id']}/cancel").status_code == 409

    wait_for_status(live, working["id"], "cancelled")
    gate.release.set()
    again = live.post(f"/runs/{working['id']}/retry")
    assert again.status_code == 201 and again.headers["location"] == f"/runs/{again.json()['id']}"
    assert again.json()["analysis_id"] == working["analysis_id"] and again.json()["seq"] == 2
    wait_for_status(live, again.json()["id"], "awaiting_approval")
    assert live.post(f"/runs/{again.json()['id']}/cancel").json()["status"] == "cancelled"

    missing = uuid.uuid4()
    assert live.post(f"/runs/{missing}/cancel").status_code == 404
    assert live.post(f"/runs/{missing}/retry").status_code == 404
    analysis = working["analysis_id"]
    assert live.post(f"/analyses/{missing}/messages/1/retry", json={}).status_code == 404
    assert live.post(f"/analyses/{analysis}/messages/1/retry", json={}).status_code == 409


def test_a_stopped_chat_calculation_says_so_in_the_chat(make_runner, repository):
    runner = make_runner(answers())
    analysis, first = repository.create_analysis(QUESTION, "test-model", "ecommerce")
    runner.cancel(first.id)
    run = repository.create_run("[test] Late rate by state", "test-model", analysis_id=analysis.id, trigger="chat")
    runner.start(run.id)
    runner.cancel(run.id)
    message = repository.list_messages(analysis.id)[-1]
    assert (message.kind, message.content) == ("answer", "Calculation 2 was stopped, so there is no new result.")
    assert message.details == {"result_of": 2, "status": "cancelled", "continue_from": "sql_analysis"}


def test_rename_edit_and_continue_over_the_api(live):
    live.answers += [answers(), answers(), answers()]
    first = live.post("/runs", json={"question": QUESTION}).json()
    analysis = first["analysis_id"]
    wait_for_status(live, first["id"], "awaiting_approval")
    assert live.put(f"/analyses/{analysis}/brief", json={"brief": QUESTION}).status_code == 409  # still working

    named = live.patch(f"/analyses/{analysis}", json={"title": "  [test]  Delays "})
    assert named.status_code == 200 and named.json()["title"] == "[test] Delays"
    assert live.patch(f"/analyses/{analysis}", json={"title": "  "}).status_code == 422
    assert live.patch(f"/analyses/{uuid.uuid4()}", json={"title": "x"}).status_code == 404

    live.post(f"/runs/{first['id']}/cancel")
    again = live.post(f"/runs/{first['id']}/retry", json={"from_failed_step": True})
    assert again.status_code == 201
    wait_for_status(live, again.json()["id"], "awaiting_approval")
    live.post(f"/runs/{again.json()['id']}/cancel")

    changed = live.put(f"/analyses/{analysis}/brief", json={"brief": "[test] A better brief"})
    assert changed.status_code == 201 and changed.json()["question"] == "[test] A better brief"
    assert live.get(f"/analyses/{analysis}").json()["title"] == "[test] Delays"
    wait_for_status(live, changed.json()["id"], "awaiting_approval")
    live.post(f"/runs/{changed.json()['id']}/cancel")
    assert live.put(f"/analyses/{analysis}/brief", json={"brief": " a "}).status_code == 422
    refused = live.post(f"/analyses/{analysis}/messages", json={"text": "Hi", "edit_of": 1})
    assert refused.status_code == 409 and "newest question" in refused.json()["detail"]
