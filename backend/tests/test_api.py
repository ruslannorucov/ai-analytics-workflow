"""API tests with FastAPI's TestClient (requests go to the app in-process, no server needed)."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_analyst_chat, get_run_executor
from app.chat import AnalystChat, ChatDecision
from app.config import load_settings
from app.main import create_app
from app.models.agent_outputs import InsightOutput, OrchestratorOutput, SqlAnalysisOutput
from app.models.enums import RunStatus, StepStatus
from fakes import FakeLlm
from logins import cookie
from test_chat import FINAL, add_result, finished_analysis
from test_reports import ANALYSIS, PLAN, REPORT

QUESTION = "[test] Analyze why customer delivery delays increased during the last three months."


class RecordingExecutor:
    """Stands in for RunExecutor: remembers which runs were started, runs nothing (no LLM calls)."""

    def __init__(self):
        self.started = []

    def start(self, run_id):
        self.started.append(run_id)


@pytest.fixture(scope="module")
def executor():
    return RecordingExecutor()


@pytest.fixture(scope="module")
def client(db_settings, repository, executor):  # repository: skips when the database is not reachable
    app = create_app(db_settings)
    app.dependency_overrides[get_run_executor] = lambda: executor
    with TestClient(app) as test_client:
        yield test_client


def test_health_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["checks"]["dataset_ecommerce"] == {"status": "ok", "detail": "9 approved views"}
    assert body["checks"]["dataset_restaurant"] == {"status": "ok", "detail": "11 approved views"}
    assert body["checks"]["dataset_bank"] == {"status": "ok", "detail": "9 approved views"}
    assert body["checks"]["run_history_database"]["status"] == "ok"


def test_workflow_structure(client):
    body = client.get("/workflow").json()
    assert [n["id"] for n in body["nodes"]] == ["excel", "orchestrator", "sql_analysis", "data_quality", "insight"]
    assert body["entry_node"] == "excel" and body["start_nodes"] == ["excel", "orchestrator"]
    assert [(e["source"], e["target"]) for e in body["edges"]] == [
        ("excel", "orchestrator"), ("orchestrator", "sql_analysis"), ("sql_analysis", "data_quality"), ("data_quality", "insight"),
    ]
    assert "status" not in body["nodes"][0]  # states come only from real execution events
    assert [n["checkpoint"] and n["checkpoint"]["id"] for n in body["nodes"]] == [None, "plan_review", "sql_review", None, None]
    assert [n["only_for"] for n in body["nodes"]] == ["file", None, None, None, None]


def test_create_and_read_run(client, db_settings, executor):
    response = client.post("/runs", json={"question": f"  {QUESTION}  "})
    assert response.status_code == 201
    run = response.json()
    assert run["question"] == QUESTION
    assert run["status"] == "pending"
    assert str(executor.started[-1]) == run["id"]  # handed to the background executor
    assert run["model"] == db_settings.available_models[0]
    assert response.headers["location"] == f"/runs/{run['id']}"

    detail = client.get(f"/runs/{run['id']}").json()
    assert detail["id"] == run["id"] and detail["steps"] == []

    listed = client.get("/runs", params={"limit": 5}).json()
    assert listed["limit"] == 5 and run["id"] in [r["id"] for r in listed["items"]]
    assert run["dataset"] == "ecommerce"  # the default dataset of the test settings


def test_create_and_read_analysis(client, executor):
    response = client.post("/analyses", json={"brief": f"  {QUESTION}  ", "dataset": "restaurant"})
    assert response.status_code == 201
    analysis = response.json()
    assert analysis["brief"] == QUESTION and analysis["dataset"] == "restaurant" and analysis["kind"] == "analysis"
    run = analysis["run"]
    assert (run["analysis_id"], run["seq"], run["trigger"], run["status"]) == (analysis["id"], 1, "initial", "pending")
    assert str(executor.started[-1]) == run["id"]
    assert response.headers["location"] == f"/analyses/{analysis['id']}"

    detail = client.get(f"/analyses/{analysis['id']}").json()
    assert [r["id"] for r in detail["runs"]] == [run["id"]]
    listed = client.get("/analyses", params={"limit": 100}).json()["items"]
    [summary] = [a for a in listed if a["id"] == analysis["id"]]
    assert summary["run_count"] == 1 and summary["status"] == "pending"
    assert client.get(f"/runs/{run['id']}").json()["analysis_id"] == analysis["id"]


def test_create_analysis_rejects_bad_input(client):
    assert client.post("/analyses", json={"brief": "   "}).status_code == 422
    assert "Unknown dataset" in client.post("/analyses", json={"brief": QUESTION, "dataset": "x"}).json()["detail"]
    assert client.get(f"/analyses/{uuid.uuid4()}").status_code == 404


def test_delete_analysis(client, repository):
    analysis, run = repository.create_analysis(QUESTION, "test-model", "ecommerce")
    assert client.delete(f"/analyses/{analysis.id}").status_code == 409  # its run is still pending
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")
    assert client.delete(f"/analyses/{analysis.id}").status_code == 204
    assert client.get(f"/analyses/{analysis.id}").status_code == 404
    assert client.get(f"/runs/{run.id}").status_code == 404
    assert client.delete(f"/analyses/{analysis.id}").status_code == 404


def test_run_records_its_dataset(client):
    run = client.post("/runs", json={"question": "[test] Net sales by branch", "dataset": "restaurant"}).json()
    assert run["dataset"] == "restaurant"
    assert client.get(f"/runs/{run['id']}").json()["dataset"] == "restaurant"


def test_datasets_list_comes_from_the_templates(client):
    body = client.get("/datasets").json()
    assert body["default"] == "ecommerce"
    by_id = {item["id"]: item for item in body["items"]}
    assert set(by_id) == {"ecommerce", "restaurant", "bank"}
    assert by_id["restaurant"]["name"] == "Restaurant demo"
    assert by_id["restaurant"]["currency"] == "AZN"
    assert by_id["restaurant"]["sample_questions"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"question": "   "}, "The question is empty."),
        ({"question": "x" * 5000}, "longer than"),
        ({"question": QUESTION, "model": "unknown-model"}, "is not available"),
        ({"question": QUESTION, "dataset": "weather"}, "Unknown dataset 'weather'"),
    ],
)
def test_create_run_rejects_bad_input(client, body, message):
    response = client.post("/runs", json=body)
    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_create_run_requires_question(client):
    assert client.post("/runs", json={}).status_code == 422


def test_unknown_run_is_404(client):
    assert client.get(f"/runs/{uuid.uuid4()}").status_code == 404
    assert client.get("/runs/not-a-uuid").status_code == 422


def test_list_limit_is_bounded(client):
    assert client.get("/runs", params={"limit": 1000}).status_code == 422


def test_health_reports_unreachable_databases_without_secrets():
    """No database needed: both URLs point to a closed port."""
    settings = load_settings(
        _env_file=None,
        analytics_database_url="postgresql://analytics_reader:ReaderSecret1@127.0.0.1:1/postgres",
        app_database_url="postgresql://app_writer:WriterSecret1@127.0.0.1:1/postgres",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "degraded"
        assert {c["status"] for c in body["checks"].values()} == {"error"}
        assert "Secret1" not in response.text
        assert "127.0.0.1" not in response.text  # no host names or driver messages either

        runs = client.get("/runs")
        assert runs.status_code == 503
        assert runs.json() == {"detail": "The run history database is not reachable."}


@pytest.fixture
def locked_client(db_settings, repository, executor):
    """The API as anybody can look at it (public_view); to work, a login is needed."""
    settings = db_settings.model_copy(update={"access_mode": "public_view"})
    app = create_app(settings)
    app.dependency_overrides[get_run_executor] = lambda: executor
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize("headers", [{}, {"Cookie": "session=wrong"}, {"Cookie": "session="}])
def test_a_login_guards_the_actions_that_spend_tokens(locked_client, executor, headers):
    started = len(executor.started)
    response = locked_client.post("/runs", json={"question": QUESTION}, headers=headers)
    assert response.status_code == 401
    assert locked_client.post("/analyses", json={"brief": QUESTION}, headers=headers).status_code == 401
    assert response.json() == {"detail": "Log in to do this."}
    approval = locked_client.post(f"/runs/{uuid.uuid4()}/approval", json={"approved": True}, headers=headers)
    assert approval.status_code == 401  # checked before the run is even looked up
    assert len(executor.started) == started  # nothing was started


def test_a_member_works_and_reading_stays_open(locked_client, executor):
    response = locked_client.post("/runs", json={"question": QUESTION}, headers=cookie(locked_client))
    assert response.status_code == 201
    run_id = response.json()["id"]
    assert locked_client.get(f"/runs/{run_id}").status_code == 200  # anyone can read and replay
    assert locked_client.get("/runs").status_code == 200
    assert locked_client.get("/workflow").status_code == 200


def test_delete_run(client, repository):
    run = repository.create_run(QUESTION, "test-model", "ecommerce")
    assert client.delete(f"/runs/{run.id}").status_code == 409  # still pending
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")

    assert client.delete(f"/runs/{run.id}").status_code == 204
    assert client.get(f"/runs/{run.id}").status_code == 404
    assert client.get(f"/runs/{run.id}/events").status_code == 404
    assert str(run.id) not in [r["id"] for r in client.get("/runs", params={"limit": 100}).json()["items"]]
    assert client.delete(f"/runs/{run.id}").status_code == 404


def test_capability_gaps_list(client, repository):
    from app.models.agent_outputs import CapabilityGap

    run = repository.create_run(QUESTION, "test-model", dataset="restaurant")
    gap = CapabilityGap(request="Send the report by email", kind="capability", reason="No email delivery.")
    repository.add_capability_gaps(run.id, "orchestrator", [gap])
    items = client.get("/capability-gaps", params={"limit": 200}).json()["items"]
    [listed] = [item for item in items if item["run_id"] == str(run.id)]
    assert listed["kind"] == "capability" and listed["request"] == "Send the report by email"
    assert listed["question"] == QUESTION and listed["dataset"] == "restaurant"

    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")
    assert client.delete(f"/runs/{run.id}").status_code == 204  # removed from the history: gone from the log
    items = client.get("/capability-gaps", params={"limit": 200}).json()["items"]
    assert str(run.id) not in [item["run_id"] for item in items]
    assert client.get("/capability-gaps", params={"limit": 1000}).status_code == 422


def test_delete_needs_a_login(locked_client, repository):
    run = repository.create_run(QUESTION, "test-model", "ecommerce")
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")
    assert locked_client.delete(f"/runs/{run.id}").status_code == 401
    assert locked_client.delete(f"/runs/{run.id}", headers=cookie(locked_client)).status_code == 204


def test_report_pdf(client, repository):
    run = repository.create_run(QUESTION, "test-model", "ecommerce")
    assert client.get(f"/runs/{run.id}/report.pdf").status_code == 409  # no report yet

    outputs = [
        OrchestratorOutput(status="completed", summary="Plan.", next_action="continue", payload=PLAN),
        SqlAnalysisOutput(status="completed", summary="Ran.", next_action="continue", payload=ANALYSIS),
        InsightOutput(status="completed", summary="Done.", next_action="stop", payload=REPORT),
    ]
    for output in outputs:
        step = repository.start_step(run.id, output.agent.value)
        repository.finish_step(step.id, StepStatus.COMPLETED, output=output.model_dump(mode="json"))
    repository.finish_run(run.id, RunStatus.COMPLETED)

    response = client.get(f"/runs/{run.id}/report.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith('attachment; filename="analytics-report-')
    assert response.content.startswith(b"%PDF-")
    assert client.get(f"/runs/{uuid.uuid4()}/report.pdf").status_code == 404


def _finished_report_run(repository):
    run = repository.create_run(QUESTION, "test-model", "ecommerce")
    outputs = [
        OrchestratorOutput(status="completed", summary="Plan.", next_action="continue", payload=PLAN),
        SqlAnalysisOutput(status="completed", summary="Ran.", next_action="continue", payload=ANALYSIS),
        InsightOutput(status="completed", summary="Done.", next_action="stop", payload=REPORT),
    ]
    for output in outputs:
        step = repository.start_step(run.id, output.agent.value)
        repository.finish_step(step.id, StepStatus.COMPLETED, output=output.model_dump(mode="json"))
    repository.finish_run(run.id, RunStatus.COMPLETED)
    return run


def test_report_chart_edits(client, repository):
    run = _finished_report_run(repository)
    url = f"/runs/{run.id}/report/charts"
    first = client.get(url).json()
    # A run from before charts: the report shows our suggestion, nothing edited yet.
    assert first["version"] == 0 and first["charts"] == first["original"]
    [chart] = first["charts"]
    assert (chart["query"], chart["x"], chart["y"]) == ("Monthly late delivery rate", "month", ["late_pct"])

    # Save: names are matched without regard to case and stored exactly.
    bar = {**chart, "type": "bar", "x": "MONTH", "title": "March was the worst month", "caption": "See March."}
    saved = client.put(url, json={"charts": [bar], "base_version": 0})
    assert saved.status_code == 200
    assert saved.json()["version"] == 1 and saved.json()["charts"][0]["x"] == "month"
    assert saved.json()["original"] == first["original"]

    # An edit based on an old version is refused: no edit is lost silently.
    assert client.put(url, json={"charts": [], "base_version": 0}).status_code == 409
    assert client.put(url, json={"charts": [], "base_version": 1}).json()["charts"] == []  # version 2: no charts

    # A chart that cannot be drawn from the stored rows is refused with the reason.
    for wrong, reason in [({"y": ["month"]}, "number column"), ({"query": "Other"}, "no query"),
                          ({"x": "nope"}, 'no column "nope"')]:
        response = client.put(url, json={"charts": [{**chart, **wrong}], "base_version": 2})
        assert response.status_code == 422 and reason in response.json()["detail"], response.json()
    assert client.put(url, json={"charts": [chart] * 5, "base_version": 2}).status_code == 422  # at most 4

    # Undo goes back one version, reset goes back to the agents' charts.
    assert client.post(f"{url}/undo").json()["version"] == 1
    assert client.get(url).json()["charts"][0]["title"] == "March was the worst month"
    assert client.delete(url).json() == first
    assert client.post(f"{url}/undo").json() == first  # nothing to undo: unchanged

    assert client.get(f"/runs/{uuid.uuid4()}/report/charts").status_code == 404
    assert client.get(f"/runs/{repository.create_run(QUESTION, 'test-model', 'ecommerce').id}/report/charts").status_code == 409


def test_report_pdf_shows_the_edited_charts(client, repository):
    run = _finished_report_run(repository)
    chart = client.get(f"/runs/{run.id}/report/charts").json()["charts"][0]
    client.put(f"/runs/{run.id}/report/charts", json={"charts": [{**chart, "type": "bar"}], "base_version": 0})
    assert client.get(f"/runs/{run.id}/report.pdf").content.startswith(b"%PDF-")


def test_report_edits_need_a_login(locked_client, repository):
    run = _finished_report_run(repository)
    url = f"/runs/{run.id}/report/charts"
    assert locked_client.get(url).status_code == 200  # reading stays open
    assert locked_client.put(url, json={"charts": [], "base_version": 0}).status_code == 401
    assert locked_client.post(f"{url}/undo").status_code == 401
    assert locked_client.delete(url).status_code == 401
    ok = locked_client.put(url, json={"charts": [], "base_version": 0}, headers=cookie(locked_client))
    assert ok.status_code == 200


def test_analysis_chat(client, db_settings, repository, datasets, executor):
    llm = FakeLlm({"ChatDecision": [
        ChatDecision(action="answer", reply="It peaked at 21.4% in March.", cited=["q1_late_pct_max"]),
        ChatDecision(action="calculate", reply="I will calculate it.", task="Late rate in SP by month, 2018."),
        ChatDecision(action="offer_calculation", reply="Not calculated yet. Shall I?", task="Late rate in RJ, 2018."),
    ]})
    chat = AnalystChat(db_settings, repository, datasets, start_run=executor.start, llm_factory=lambda m, b: llm)
    client.app.dependency_overrides[get_analyst_chat] = lambda: chat
    try:
        analysis, _ = finished_analysis(repository)
        url = f"/analyses/{analysis.id}/messages"
        assert client.get(url).json() == {"items": []}

        response = client.post(url, json={"text": "  When was it worst?  "})
        assert response.status_code == 201
        question, answer = response.json()["items"]
        assert (question["kind"], question["content"]) == ("question", "When was it worst?")
        assert answer["kind"] == "answer" and answer["details"]["number_check"]["checked"] == ["21.4"]

        _, calculation = client.post(url, json={"text": "And SP?"}).json()["items"]
        assert calculation["kind"] == "calculation" and str(executor.started[-1]) == calculation["run_id"]
        busy = client.post(url, json={"text": "And RJ?"})  # the calculation has not finished
        assert busy.status_code == 409 and "still working" in busy.json()["detail"]
        assert [m["seq"] for m in client.get(url).json()["items"]] == [1, 2, 3, 4]
        detail = client.get(f"/analyses/{analysis.id}").json()
        assert [r["trigger"] for r in detail["runs"]] == ["initial", "chat"]
        repository.finish_run(uuid.UUID(calculation["run_id"]), RunStatus.FAILED, error="stopped in test")

        _, offer = client.post(url, json={"text": "And RJ?", "run_id": calculation["run_id"]}).json()["items"]
        assert offer["kind"] == "offer" and offer["details"]["task"] == "Late rate in RJ, 2018."
        accept = f"{url}/{offer['id']}/accept"
        response = client.post(accept)
        assert response.status_code == 201
        yes, started = response.json()["items"]
        assert started["kind"] == "calculation" and started["details"]["offer"] == offer["id"]
        repository.finish_run(uuid.UUID(started["run_id"]), RunStatus.FAILED, error="stopped in test")
        assert client.post(accept).status_code == 409  # taken already
        assert client.post(f"/analyses/{uuid.uuid4()}/messages/1/accept").status_code == 404

        assert client.post(url, json={"text": "   "}).status_code == 422
        assert client.post(url, json={"text": "x" * (db_settings.max_question_length + 1)}).status_code == 422
        missing = f"/analyses/{uuid.uuid4()}/messages"
        assert client.get(missing).status_code == 404
        assert client.post(missing, json={"text": "Hello?"}).status_code == 404
    finally:
        client.app.dependency_overrides.pop(get_analyst_chat)


def test_analysis_chat_needs_a_login(locked_client):
    url = f"/analyses/{uuid.uuid4()}/messages"
    assert locked_client.post(url, json={"text": "Hello?"}).status_code == 401  # before the analysis is looked up
    assert locked_client.post(f"{url}/1/accept").status_code == 401
    assert locked_client.get(url).status_code == 404  # reading stays open


def test_final_report(client, db_settings, repository, datasets, executor):
    llm = FakeLlm({"FinalReportText": [FINAL]})
    chat = AnalystChat(db_settings, repository, datasets, start_run=executor.start, llm_factory=lambda m, b: llm)
    client.app.dependency_overrides[get_analyst_chat] = lambda: chat
    try:
        analysis, first = finished_analysis(repository)
        url = f"/analyses/{analysis.id}/final-report"
        assert client.get(url).status_code == 404
        refused = client.post(url)
        assert refused.status_code == 409 and "at least two results" in refused.json()["detail"]

        second = add_result(repository, analysis)
        response = client.post(url)
        assert response.status_code == 201
        _, answer = response.json()["items"]
        assert answer["kind"] == "final_report" and answer["details"]["version"] == 1

        view = client.get(url).json()
        assert (view["version"], view["source"], view["new_results"]) == (1, "button", [])
        assert view["content"]["headline"] == FINAL.headline
        assert [s["seq"] for s in view["sections"]] == [1, 2]
        assert view["sections"][1]["run_id"] == str(second.id) and view["sections"][0]["report"]["headline"]
        assert view["sections"][0]["analysis"]["queries"][0]["columns"] == ["month", "late_pct"]

        third = add_result(repository, analysis, "Late rate by seller in 2018.")
        assert client.get(url).json()["new_results"] == [str(third.id)]  # combine again to add it
        assert client.post(f"/analyses/{uuid.uuid4()}/final-report").status_code == 404
    finally:
        client.app.dependency_overrides.pop(get_analyst_chat)


def test_final_report_needs_a_login(locked_client):
    assert locked_client.post(f"/analyses/{uuid.uuid4()}/final-report").status_code == 401


def test_report_exports(client, repository):
    run = _finished_report_run(repository)
    for fmt, media in [("pptx", "presentationml.presentation"), ("xlsx", "spreadsheetml.sheet")]:
        response = client.get(f"/runs/{run.id}/report.{fmt}")
        assert response.status_code == 200 and response.headers["content-type"].endswith(media)
        assert f'.{fmt}"' in response.headers["content-disposition"] and response.content.startswith(b"PK")
    assert client.get(f"/runs/{run.id}/report.docx").status_code == 422


def test_final_report_exports(client, db_settings, repository, datasets, executor):
    llm = FakeLlm({"FinalReportText": [FINAL]})
    chat = AnalystChat(db_settings, repository, datasets, start_run=executor.start, llm_factory=lambda m, b: llm)
    client.app.dependency_overrides[get_analyst_chat] = lambda: chat
    try:
        analysis, _ = finished_analysis(repository)
        add_result(repository, analysis)
        url = f"/analyses/{analysis.id}/final-report"
        assert client.get(f"{url}.pdf").status_code == 404
        client.post(url)
        pdf = client.get(f"{url}.pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-") and "-v1.pdf" in pdf.headers["content-disposition"]
        for fmt in ("pptx", "xlsx"):
            assert client.get(f"{url}.{fmt}").content.startswith(b"PK")
    finally:
        client.app.dependency_overrides.pop(get_analyst_chat)
