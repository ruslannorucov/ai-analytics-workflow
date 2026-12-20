"""Phase 5 end to end through the API: POST /runs starts a real background run,
GET /runs/{id}/events streams its events (SSE), POST /runs/{id}/approval resumes it.

The agents use the fake LLM; the database, the SQL guard, the thread pool and the
SSE stream are real. Test runs stay in app.runs with questions starting with "[test]".
"""

import json
import time
import uuid

import pytest
from fakes import FakeLlm
from fastapi.testclient import TestClient
from test_workflow import PLAN, QUESTION, REPORT, SQL, data_source  # noqa: F401  (data_source is a fixture)

from app.agents import ApprovalDecision
from app.api.deps import get_run_executor
from app.llm.errors import LlmConfigError
from app.main import create_app
from app.models.enums import NodeId, RunStatus, StepStatus
from app.workflow.executor import RunExecutor
from app.workflow.runner import INTERRUPTED_ERROR, RunNotResumableError, WorkflowRunner


def _answers():
    return {"OrchestratorDecision": [PLAN], "SqlProposal": [SQL], "InsightReport": [REPORT]}


@pytest.fixture
def live(db_settings, data_source, repository):  # noqa: F811
    """An API whose runs execute for real in background threads, with a fresh fake LLM per run."""
    settings = db_settings.model_copy(update={"sse_poll_interval_seconds": 0.05})
    llms: list[FakeLlm] = []

    def llm_factory(model, budget, observer):
        llms.append(FakeLlm(_answers()))
        return llms[-1]

    runner = WorkflowRunner(settings, data_source, repository, llm_factory=llm_factory)
    executor = RunExecutor(runner, max_workers=2)
    app = create_app(settings)
    app.dependency_overrides[get_run_executor] = lambda: executor
    with TestClient(app) as client:
        client.runner, client.llms = runner, llms
        yield client
    executor.shutdown()


def sse_events(lines):
    """Parse the SSE wire format into dicts with id, event and data (JSON)."""
    event = {}
    for line in lines:
        if line == "":
            if "data" in event:
                yield event
            event = {}
        elif line.startswith(":"):
            continue  # keep-alive comment
        else:
            field, _, value = line.partition(": ")
            event[field] = json.loads(value) if field == "data" else value


def wait_for_status(client, run_id, status, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/runs/{run_id}").json()
        if run["status"] == status:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not reach {status}; last status {run['status']}")


def test_live_stream_follows_the_run_through_approval(live):
    run = live.post("/runs", json={"question": QUESTION}).json()
    assert run["status"] == "pending"  # the response does not wait for the agents

    received = []
    with live.stream("GET", f"/runs/{run['id']}/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for event in sse_events(response.iter_lines()):
            received.append(event)
            if event["event"] == "awaiting_approval":
                # The run is paused; the reviewer sees the guarded SQL in the event.
                assert [q["purpose"] for q in event["data"]["payload"]["queries"]] == [
                    "Monthly late delivery rate", "Late orders by customer state",
                ]
                answer = live.post(f"/runs/{run['id']}/approval", json={"approved": True})
                assert answer.status_code == 202 and answer.json()["status"] == "running"

    types = [e["event"] for e in received if e["event"] != "log"]
    assert types == [
        "run_started",
        "node_started", "node_completed", "data_passed",
        "node_started", "awaiting_approval", "approval_received", "node_completed", "data_passed",
        "node_started", "node_completed",
        "run_completed",
    ]  # the stream ended by itself after run_completed
    seqs = [int(e["id"]) for e in received]
    assert seqs == list(range(1, len(received) + 1))
    assert all(e["data"]["seq"] == int(e["id"]) and e["data"]["run_id"] == run["id"] for e in received)
    assert received[-1]["data"]["payload"]["status"] == "completed"
    assert wait_for_status(live, run["id"], "completed")["final_result"]["payload"]["headline"] == REPORT.headline


def test_finished_run_is_replayed_and_reconnect_skips_seen_events(live):
    run = live.post("/runs", json={"question": QUESTION}).json()
    wait_for_status(live, run["id"], "awaiting_approval")
    assert live.post(f"/runs/{run['id']}/approval", json={"approved": False}).status_code == 202
    wait_for_status(live, run["id"], "rejected")

    with live.stream("GET", f"/runs/{run['id']}/events") as response:
        everything = list(sse_events(response.iter_lines()))
    assert everything[-1]["event"] == "run_completed"
    assert everything[-1]["data"]["payload"]["status"] == "rejected"

    # A browser that reconnects sends the last id it saw: only newer events follow.
    with live.stream("GET", f"/runs/{run['id']}/events", headers={"Last-Event-ID": "3"}) as response:
        rest = list(sse_events(response.iter_lines()))
    assert [int(e["id"]) for e in rest] == [int(e["id"]) for e in everything][3:]
    with live.stream("GET", f"/runs/{run['id']}/events", params={"after": len(everything) - 1}) as response:
        assert [e["event"] for e in sse_events(response.iter_lines())] == ["run_completed"]


def test_rejection_with_feedback_pauses_again(live):
    run = live.post("/runs", json={"question": QUESTION}).json()
    wait_for_status(live, run["id"], "awaiting_approval")
    live.llms[-1].answers["SqlProposal"].append(SQL)
    answer = live.post(f"/runs/{run['id']}/approval", json={"approved": False, "feedback": "Only the trend."})
    assert answer.status_code == 202

    wait_for_status(live, run["id"], "awaiting_approval")
    assert "Only the trend." in live.llms[-1].calls_for("SqlProposal")[1]["user"]
    steps = live.get(f"/runs/{run['id']}").json()["steps"]
    assert [(s["node_id"], s["status"]) for s in steps][-1] == ("sql_analysis", "awaiting_approval")


def test_approval_errors(live, repository):
    missing = uuid.uuid4()
    assert live.post(f"/runs/{missing}/approval", json={"approved": True}).status_code == 404
    assert live.get(f"/runs/{missing}/events").status_code == 404

    run = live.post("/runs", json={"question": QUESTION}).json()
    wait_for_status(live, run["id"], "awaiting_approval")
    assert live.post(f"/runs/{run['id']}/approval", json={"approved": "maybe"}).status_code == 422
    assert live.post(f"/runs/{run['id']}/approval", json={"approved": True, "extra": 1}).status_code == 422

    assert live.post(f"/runs/{run['id']}/approval", json={"approved": True}).status_code == 202
    second = live.post(f"/runs/{run['id']}/approval", json={"approved": True})
    assert second.status_code == 409  # answered already
    wait_for_status(live, run["id"], "completed")
    finished = live.post(f"/runs/{run['id']}/approval", json={"approved": True})
    assert finished.status_code == 409 and "completed, not awaiting approval" in finished.json()["detail"]


def test_only_the_first_of_two_decisions_wins(live):
    """Two reviewers press Approve at the same moment: the runner's lock lets one through."""
    run = live.post("/runs", json={"question": QUESTION}).json()
    run_id = uuid.UUID(run["id"])
    wait_for_status(live, run["id"], "awaiting_approval")
    live.runner.accept_decision(run_id, ApprovalDecision(approved=True))
    with pytest.raises(RunNotResumableError):
        live.runner.accept_decision(run_id, ApprovalDecision(approved=False))
    assert live.runner.continue_run(run_id).status is RunStatus.COMPLETED


@pytest.mark.parametrize(("problem", "shown"), [
    (LlmConfigError("GEMINI_API_KEY is not set."), "The run could not start: GEMINI_API_KEY is not set."),
    (RuntimeError("socket at /var/run/x"), "The run could not start because of an internal error (ref "),
])
def test_run_that_cannot_start_fails_visibly(db_settings, data_source, repository, problem, shown):  # noqa: F811
    def broken_factory(model, budget, observer):
        raise problem

    runner = WorkflowRunner(db_settings, data_source, repository, llm_factory=broken_factory)
    run = repository.create_run(QUESTION, "test-model")
    outcome = runner.start(run.id)

    # Our own configuration messages are shown; anything else only as a reference.
    assert outcome.status is RunStatus.FAILED and outcome.error.startswith(shown)
    assert "/var/run" not in outcome.error
    events = repository.list_events(run.id)
    assert [e.event_type for e in events] == ["run_started", "run_completed"]
    assert events[-1].payload["status"] == "failed"


def test_runs_left_by_a_stopped_server_are_marked_failed(db_settings, data_source, repository):  # noqa: F811
    paused = repository.create_run(QUESTION, "test-model")
    repository.start_run(paused.id)
    step = repository.start_step(paused.id, NodeId.SQL_ANALYSIS)
    repository.set_step_status(step.id, StepStatus.AWAITING_APPROVAL)
    repository.set_run_status(paused.id, RunStatus.AWAITING_APPROVAL)
    queued = repository.create_run(QUESTION, "test-model")

    # A new process starts: its runner knows nothing about these runs.
    runner = WorkflowRunner(db_settings, data_source, repository, llm_factory=lambda *args: FakeLlm())
    recovered = runner.recover_interrupted_runs()

    assert {paused.id, queued.id} <= set(recovered)
    for run_id in (paused.id, queued.id):
        run = repository.get_run(run_id)
        assert run.status is RunStatus.FAILED and run.error == INTERRUPTED_ERROR
    assert repository.get_run(queued.id).duration_ms is None  # it never started
    assert repository.list_steps(paused.id)[0].status is StepStatus.FAILED
    events = [(e.event_type, e.node_id) for e in repository.list_events(paused.id)]
    assert events[-2:] == [("node_failed", "sql_analysis"), ("run_completed", None)]
    with pytest.raises(RunNotResumableError):
        runner.resume(paused.id, ApprovalDecision(approved=True))
