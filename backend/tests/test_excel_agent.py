"""Uploaded files end to end: the uploads API, the dataset catalog and the Excel Agent in a real run.

Needs the local PostgreSQL (uploads are stored in app.uploads); SQL over the file runs in DuckDB.
"""

import os

import pytest
from fakes import FakeLlm
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agents import ApprovalDecision
from app.agents.orchestrator import OrchestratorDecision
from app.agents.state import SqlProposal
from app.api.deps import get_run_executor
from app.datasets import DatasetCatalog, UnknownDatasetError, load_templates
from app.datasource.duckdb import DuckDbDataSource
from app.main import create_app
from app.models.agent_outputs import InsightReport
from app.models.enums import RunStatus, StepStatus
from app.uploads import prepare_upload
from app.workflow.runner import WorkflowRunner
from test_api import RecordingExecutor
from test_uploads import BRANCHES, SALES, xlsx

QUESTION = "[test] How did sales change from January to February?"
CODE = {"X-Access-Code": "open-sesame-2026"}


@pytest.fixture(scope="module")
def executor():
    return RecordingExecutor()


@pytest.fixture(scope="module")
def client(db_settings, repository, executor):
    settings = db_settings.model_copy(update={"demo_access_code": SecretStr(CODE["X-Access-Code"]),
                                              "upload_max_bytes": 20_000})
    app = create_app(settings)
    app.dependency_overrides[get_run_executor] = lambda: executor
    with TestClient(app) as test_client:
        yield test_client


def upload(client, filename="Sales 2026.xlsx", content=None, **params):
    return client.post("/uploads", params={"filename": filename, **params}, headers=CODE,
                       content=xlsx(Sales=SALES, Branches=BRANCHES) if content is None else content)


# -- uploads API ------------------------------------------------------------------------------


def test_upload_list_analyse_and_remove(client, executor):
    response = upload(client, filename="C:\\Users\\me\\Sales 2026.xlsx")
    assert response.status_code == 201, response.text
    body = response.json()
    file_id = body["id"]
    assert file_id.startswith("file_") and response.headers["location"] == f"/uploads/{file_id}"
    assert (body["name"], body["filename"]) == ("Sales 2026", "Sales 2026.xlsx")  # no folders of the user's PC
    assert [t["name"] for t in body["profile"]["tables"]] == ["sales", "branches"]
    assert {m["column"] for m in body["profile"]["masked"]} == {"musteri_adi", "email", "note"}
    assert 0 < body["data_bytes"] < body["size_bytes"] * 2 and "data" not in body  # the bytes are never sent back

    assert file_id in [u["id"] for u in client.get("/uploads").json()["items"]]
    assert client.get(f"/uploads/{file_id}").json()["profile"] == body["profile"]

    analysis = client.post("/analyses", json={"brief": QUESTION, "dataset": file_id}, headers=CODE)
    assert analysis.status_code == 201, analysis.text
    assert analysis.json()["dataset"] == file_id and executor.started

    assert client.delete(f"/uploads/{file_id}").status_code == 401
    assert client.delete(f"/uploads/{file_id}", headers=CODE).status_code == 204
    assert client.get(f"/uploads/{file_id}").status_code == 404
    assert file_id not in [u["id"] for u in client.get("/uploads").json()["items"]]
    assert client.delete(f"/uploads/{file_id}", headers=CODE).status_code == 404
    gone = client.post("/analyses", json={"brief": QUESTION, "dataset": file_id}, headers=CODE)
    assert gone.status_code == 422 and "removed" in gone.json()["detail"]


def test_a_named_csv_upload(client):
    response = upload(client, filename="orders.csv", content=b"order;amount\n1;10,5\n2;20\n", name="  Orders  ")
    assert response.status_code == 201
    assert response.json()["name"] == "Orders" and response.json()["profile"]["masked"] == []
    assert client.delete(f"/uploads/{response.json()['id']}", headers=CODE).status_code == 204


@pytest.mark.parametrize("filename, content, status, detail", [
    ("report.pdf", b"%PDF-1.7", 422, ".pdf is not supported"),
    ("empty.csv", b"", 422, "The file is empty."),
    ("big.csv", b"a\n" + b"1\n" * 20_000, 413, "larger than"),
])
def test_files_that_are_refused(client, filename, content, status, detail):
    response = upload(client, filename=filename, content=content)
    assert response.status_code == status and detail in response.json()["detail"]


def test_uploading_needs_the_access_code(client):
    response = client.post("/uploads", params={"filename": "a.csv"}, content=b"a\n1\n")
    assert response.status_code == 401


# -- dataset catalog ------------------------------------------------------------------------------


@pytest.fixture
def catalog(repository, datasets):
    catalog = DatasetCatalog(load_templates(), lambda t: datasets.data_source(t.id), default="ecommerce")
    catalog.attach_uploads(repository, max_rows=500, timeout_seconds=10)
    yield catalog
    catalog.close()


@pytest.fixture
def stored_upload(repository):
    """Store an upload as POST /uploads does; it is removed from the list after the test."""
    created = []

    def store(name="Sales 2026"):
        upload = _store(repository, name)
        created.append(upload.id)
        return upload

    yield store
    for upload_id in created:
        if repository.get_upload(upload_id):
            repository.hide_upload(upload_id)


def _store(repository, name):
    prepared = prepare_upload("Sales 2026.xlsx", xlsx(Sales=SALES, Branches=BRANCHES))
    upload_id = f"file_{os.urandom(6).hex()}"
    return repository.create_upload(upload_id, name, "Sales 2026.xlsx", 1000, prepared.profile, prepared.data)


def test_an_upload_is_a_dataset_read_with_duckdb(catalog, repository, stored_upload):
    stored = stored_upload()
    template = catalog.get(stored.id)
    assert template.kind == "file" and template.name == "Sales 2026"
    source = catalog.data_source(stored.id)
    assert isinstance(source, DuckDbDataSource) and source.max_rows == 500
    assert catalog.data_source(stored.id) is source  # opened once
    assert os.path.exists(source.path)

    repository.hide_upload(stored.id)
    catalog.forget(stored.id)
    assert not os.path.exists(source.path)  # the temporary copy is deleted
    with pytest.raises(UnknownDatasetError):
        catalog.get(stored.id)
    with pytest.raises(UnknownDatasetError):
        catalog.get("file_000000000000")
    assert stored.id not in catalog.ids  # the bundled datasets only


# -- the Excel Agent in a run ------------------------------------------------------------------------

MONTHLY_SQL = """
SELECT date_trunc('month', tarix) AS month, count(*) AS orders, count(DISTINCT musteri_adi) AS customers,
       sum(net_sales_azn) AS net_sales
FROM upload.sales GROUP BY 1 ORDER BY 1
"""
PLAN = OrchestratorDecision(
    answerable=True,
    reason="The sales sheet has a date and the net sales of each order.",
    plan={
        "objective": "Compare net sales of January and February 2026.",
        "steps": [
            {"step_id": 1, "agent": "sql_analysis", "task": "Monthly net sales and customers."},
            {"step_id": 2, "agent": "insight", "task": "Explain the change.", "depends_on": [1]},
        ],
        "required_views": ["sales"],
        "assumptions": [],
    },
)
SQL = SqlProposal(approach="Sales by month.", queries=[{"purpose": "Monthly net sales", "sql": MONTHLY_SQL}])
REPORT = InsightReport(
    headline="Sales fell in February.",
    answer="Net sales were lower in February than in January.",
    verified_findings=[{"statement": "February sales were lower than January sales.",
                        "evidence": ["Monthly net sales"]}],
)


def test_a_run_on_an_uploaded_file_starts_with_the_excel_agent(catalog, db_settings, repository, stored_upload):
    stored = stored_upload()
    llm = FakeLlm({"OrchestratorDecision": [PLAN], "SqlProposal": [SQL], "InsightReport": [REPORT]})
    runner = WorkflowRunner(db_settings, catalog, repository, llm_factory=lambda model, budget, observer: llm)

    outcome = runner.submit(QUESTION, dataset=stored.id)
    assert outcome.status is RunStatus.AWAITING_APPROVAL, outcome.error
    assert "upload.sales" in outcome.approval_request["queries"][0]["sql"]
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.status is RunStatus.COMPLETED, outcome.error

    steps = repository.list_steps(outcome.run_id)
    assert [(s.node_id, s.status) for s in steps] == [
        ("excel", StepStatus.COMPLETED), ("orchestrator", StepStatus.COMPLETED),
        ("sql_analysis", StepStatus.COMPLETED), ("data_quality", StepStatus.COMPLETED),
        ("insight", StepStatus.COMPLETED),
    ]
    profile = steps[0].output["payload"]
    assert profile["file_name"] == "Sales 2026"
    assert [(t["name"], t["sheet"], t["rows"]) for t in profile["tables"]] == [("branches", "Branches", 2),
                                                                              ("sales", "Sales", 4)]
    assert profile["tables"][1]["period"] == "2026-01-05 to 2026-02-28"
    assert {(m["column"], m["kind"]) for m in profile["masked"]} >= {("email", "email"), ("musteri_adi", "name")}
    assert steps[0].output["summary"] == "2 table(s), 6 rows, 3 masked column(s)"
    assert llm.calls_for("ExcelOutput") == []  # the Excel Agent is code only: no LLM call

    query = steps[2].output["payload"]["queries"][0]
    assert query["row_count"] == 2
    events = [(e.event_type, e.node_id) for e in repository.list_events(outcome.run_id) if e.event_type != "log"]
    assert events[:5] == [("run_started", None), ("node_started", "excel"), ("node_completed", "excel"),
                          ("data_passed", "excel"), ("node_started", "orchestrator")]

    plan_prompt = llm.calls_for("OrchestratorDecision")[0]["user"]
    assert "DuckDB" in plan_prompt and "Original header: Net Sales (AZN)" in plan_prompt
    for secret in ("Aysel", "aysel@example.com"):  # masked before anything reached an LLM
        assert all(secret not in call["user"] for call in llm.calls)


def test_the_chat_knows_which_columns_are_masked(catalog, db_settings, repository, stored_upload):
    from app.chat import AnalystChat, ChatDecision

    stored = stored_upload()
    analysis, run = repository.create_analysis("[test] Bonuses by team", "test-model", dataset=stored.id)
    repository.finish_run(run.id, RunStatus.COMPLETED)
    reply = "Names are masked to protect personal data, so I cannot look up one person by name."
    llm = FakeLlm({"ChatDecision": [ChatDecision(action="answer", reply=reply)]})
    chat = AnalystChat(db_settings, repository, catalog, start_run=lambda run_id: None,
                       llm_factory=lambda model, budget: llm)

    _, answer = chat.reply(analysis.id, "What is Aysel's total?")
    assert (answer.kind, answer.content) == ("answer", reply)
    call = llm.calls_for("ChatDecision")[0]
    assert "Data notes:" in call["user"] and "sales.musteri_adi (name)" in call["user"]
    assert "Masked personal data" in call["system"]  # the rule: answer, do not calculate
