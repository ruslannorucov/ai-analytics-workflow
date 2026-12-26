"""The activity log: every route is recorded or left out on purpose, and nobody can rewrite it."""

import datetime as dt
import io
import os
import re
import uuid

import psycopg
import pytest
from fakes import FakeLlm
from fastapi.testclient import TestClient
from logins import cookie
from openpyxl import load_workbook
from sqlalchemy import text
from test_auth import PASSWORD, address
from test_live_runs import _answers, wait_for_status
from test_workflow import QUESTION, SQL

from app.api.deps import get_run_executor
from app.audit import ACTIONS, NOT_RECORDED, ActivityFilter, ActivityLog, AuditRepository
from app.audit.actions import AREAS, ROUTES
from app.auth import Role
from app.history import RunHistoryError
from app.main import create_app
from app.workflow.executor import RunExecutor
from app.workflow.runner import WorkflowRunner


@pytest.fixture(scope="module")
def client(db_settings, datasets, repository):
    """A server with logins whose agents answer from a script."""
    settings = db_settings.model_copy(update={"access_mode": "private", "sse_poll_interval_seconds": 0.05})
    executor = RunExecutor(WorkflowRunner(settings, datasets, repository, llm_factory=lambda *_: FakeLlm(_answers())),
                           max_workers=2)
    app = create_app(settings)
    app.dependency_overrides[get_run_executor] = lambda: executor
    with TestClient(app) as made:
        yield made
    executor.shutdown()


@pytest.fixture(autouse=True)
def nobody_logged_in(client):
    client.cookies.clear()


@pytest.fixture
def log(repository):
    return AuditRepository(repository.transaction)


class Person:
    """Somebody who is logged in, and what the log says about them."""

    def __init__(self, client, log, role):
        self.headers, self._client, self._log = cookie(client, role), client, log
        self.user = client.app.state.auth.user_of(self.headers["Cookie"].removeprefix("session="))

    def __call__(self, method, path, expected=200, **body):
        answer = self._client.request(method, path, headers=self.headers, **body)
        assert answer.status_code == expected, answer.text
        return answer

    @property
    def rows(self):
        """Their entries, the oldest first."""
        return self._log.list(ActivityFilter(user_id=self.user.id), limit=200).items[::-1]

    @property
    def actions(self):
        return [row.action for row in self.rows]


@pytest.fixture
def person(client, log):
    return lambda role=Role.MEMBER: Person(client, log, role)


def newest(log, **only):
    return log.list(ActivityFilter(**only), limit=1).items[0]


# -- which requests ---------------------------------------------------------------------


def test_every_route_is_recorded_or_left_out_on_purpose(client):
    """A new route fails here: put it into ROUTES or NOT_RECORDED of app/audit/actions.py."""
    routes = {f"{method.upper()} {route}" for route, methods in client.app.openapi()["paths"].items() for method in methods}
    assert routes == ROUTES.keys() | NOT_RECORDED.keys() and not ROUTES.keys() & NOT_RECORDED.keys()
    assert set(ROUTES.values()) <= ACTIONS.keys() and {action.area for action in ACTIONS.values()} == set(AREAS)
    # Only looking may be left out, or requests that change nothing.
    assert {route for route in NOT_RECORDED if not route.startswith("GET ")} == {"POST /auth/link", "POST /dashboards/period"}


def test_a_refusal_is_recorded_for_every_changing_route(client, person):
    viewer = person(Role.VIEWER)
    refused = set()
    for route in ROUTES:
        method, path = route.split(" ")
        path = re.sub(r"\{(message_id|item_id)\}", "1", path).replace("{export_format}", "pdf")
        if not path.startswith("/auth") and client.request(
                method, re.sub(r"\{\w+\}", lambda _: str(uuid.uuid4()), path), headers=viewer.headers).status_code == 403:
            refused.add(ROUTES[route])
    assert len(refused) > 25 and {"analysis.created", "approval.answered", "user.changed", "log.viewed"} <= refused
    assert {row.action for row in viewer.rows if row.outcome == "refused"} == refused


def test_what_was_not_found_or_not_valid_is_not_recorded(person):
    member = person()
    member("GET", f"/analyses/{uuid.uuid4()}", 404)
    member("DELETE", f"/analyses/{uuid.uuid4()}", 404)
    member("POST", "/analyses", 422, json={"brief": "?"})
    member("POST", "/analyses", 422)
    assert member.actions == []


# -- logins and people ------------------------------------------------------------------


def test_logins_and_people(client, log, person):
    owner, email = person(Role.OWNER), address()
    invited = owner("POST", "/users", 201, json={"email": email, "name": "Aysel", "role": "viewer"}).json()
    user_id = invited["user"]["id"]
    owner("PATCH", f"/users/{user_id}", json={"role": "member", "name": "Aysel M."})
    owner("PATCH", f"/users/{user_id}", json={"active": True})
    owner("POST", f"/users/{user_id}/link", 201)
    rows = owner.rows
    assert [row.action for row in rows] == ["user.invited", "user.changed", "user.changed", "user.link_created"]
    assert {(row.target_type, row.target_id) for row in rows} == {("user", user_id)}
    assert (rows[0].details, rows[0].target_name) == ({"email": email, "role": "viewer", "team": "General"}, "Aysel")
    assert (rows[1].details["role"], rows[1].details["name"]) == ("viewer → member", "Aysel → Aysel M.")
    assert (rows[0].user_name, rows[0].user_role, rows[0].address) == (owner.user.name, "owner", "testclient")

    token = client.app.state.auth.new_link(user_id).token
    assert client.post("/auth/link/accept", json={"token": token, "password": PASSWORD}).status_code == 200
    assert client.post("/auth/logout").status_code == 204
    assert client.post("/auth/logout").status_code == 204  # nobody left: nothing happened
    assert client.post("/auth/login", json={"email": email, "password": "a wrong password"}).status_code == 401
    assert client.post("/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    assert client.post("/auth/password", json={"current": "wrong", "password": "another password"}).status_code == 422
    rows = log.list(ActivityFilter(user_id=user_id), limit=50).items[::-1]
    assert [(row.action, row.outcome) for row in rows] == [
        ("password.chosen", "done"), ("logout", "done"), ("login", "refused"), ("login", "done"),
        ("password.changed", "refused")]
    assert rows[2].user_email == email


def test_nothing_secret_is_recorded(client, log):
    typed = f"my-password-{uuid.uuid4().hex}@example.invalid"
    assert client.post("/auth/login", json={"email": typed, "password": "secret-typed-here"}).status_code == 401
    row = newest(log, area="logins")
    assert (row.user_id, row.user_name, row.outcome) == (None, "Not logged in", "refused")
    assert "No account" in row.details["account"]
    for secret in (typed, "secret-typed-here", PASSWORD):
        assert log.list(ActivityFilter(text=secret), limit=1).items == []


# -- the way of an analysis -------------------------------------------------------------


def test_an_analysis_from_the_question_to_the_export(client, person):
    member = person()
    run = member("POST", "/runs", 201, json={"question": QUESTION, "dataset": "ecommerce"}).json()
    run_id, analysis_id = run["id"], run["analysis_id"]
    client.headers.update(member.headers)
    try:
        wait_for_status(client, run_id, "awaiting_approval")
        member("POST", f"/runs/{run_id}/approval", 202, json={"approved": True})
        wait_for_status(client, run_id, "completed")
        with client.stream("GET", f"/runs/{run_id}/events") as events:
            assert events.status_code == 200 and "run_completed" in "".join(events.iter_text())
    finally:
        del client.headers["Cookie"]
    member("GET", f"/analyses/{analysis_id}")
    member("GET", f"/runs/{run_id}/report.xlsx")
    member("PATCH", f"/analyses/{analysis_id}", json={"title": "Late deliveries"})
    member("DELETE", f"/analyses/{analysis_id}", 204)

    # Asked again and again while it worked, and opened as a run and as an analysis: one look.
    assert member.actions == ["analysis.created", "analysis.viewed", "sql.approved", "report.exported",
                              "analysis.renamed", "analysis.deleted"]
    created, viewed, approved, exported, renamed, deleted = member.rows
    assert {(row.target_type, row.target_id) for row in member.rows} == {("analysis", analysis_id)}
    assert created.details == {"question": QUESTION, "data": ["ecommerce"], "result": 1}
    assert viewed.details["data"] == ["ecommerce"]
    assert [query["purpose"] for query in approved.details["sql"]] == [query.purpose for query in SQL.queries]
    assert "SELECT" in approved.details["sql"][0]["sql"].upper()
    assert exported.details["format"] == "xlsx"
    assert (renamed.target_name, deleted.target_name) == ("Late deliveries", "Late deliveries")


def test_a_rejection_keeps_its_reason(client, person):
    member = person()
    run_id = member("POST", "/runs", 201, json={"question": QUESTION, "dataset": "ecommerce"}).json()["id"]
    client.headers.update(member.headers)
    try:
        wait_for_status(client, run_id, "awaiting_approval")
        member("POST", f"/runs/{run_id}/approval", 202, json={"approved": False})
        wait_for_status(client, run_id, "rejected")
    finally:
        del client.headers["Cookie"]
    assert member.actions[-1] == "sql.rejected" and member.rows[-1].details["sql"]


# -- files and dashboards ---------------------------------------------------------------


def test_files_and_dashboards(person):
    member = person()
    upload = member("POST", "/uploads?filename=Sales.csv", 201, content=b"branch,amount\nNorth,5\nSouth,7\n").json()
    member("GET", f"/uploads/{upload['id']}")
    member("DELETE", f"/uploads/{upload['id']}", 204)
    board = member("POST", "/dashboards", 201, json={"title": "Branches"}).json()["id"]
    member("GET", f"/dashboards/{board}")
    member("GET", f"/dashboards/{board}")
    member("GET", f"/dashboards/{board}/filters")
    north = {"filters": {"fields": [{"field": "branch", "values": ["North"]}], "date": {"last": 4, "unit": "week"}}}
    member("POST", f"/dashboards/{board}/filtered", json=north)
    member("POST", f"/dashboards/{board}/refresh")  # the page does it by itself
    member("POST", f"/dashboards/{board}/refresh?force=true")
    member("PATCH", f"/dashboards/{board}", json={"title": "All branches"})
    member("DELETE", f"/dashboards/{board}", 204)
    assert member.actions == ["file.uploaded", "file.viewed", "file.deleted", "dashboard.created", "dashboard.viewed",
                              "dashboard.viewed", "dashboard.refreshed", "dashboard.changed", "dashboard.deleted"]
    rows = member.rows
    assert (rows[0].target_name, rows[0].details["file"], rows[0].details["size_bytes"]) == ("Sales", "Sales.csv", 30)
    assert rows[5].details["filters"] == ["branch: North", "period: last 4 weeks"]  # other data than the page before
    assert rows[7].details["new_name"] == rows[8].target_name == "All branches"


# -- reading it ----------------------------------------------------------------------------


def test_the_page_and_its_filters(person):
    owner, member = person(Role.OWNER), person()
    boards = [member("POST", "/dashboards", 201, json={"title": f"Board {n} 100%_x"}).json()["id"] for n in range(3)]
    mine = {"user_id": str(member.user.id)}
    page = owner("GET", "/audit", params={**mine, "limit": 2}).json()
    assert [row["target_id"] for row in page["items"]] == boards[:0:-1] and page["more"]
    assert page["items"][0]["label"] == "Dashboard created"
    rest = owner("GET", "/audit", params={**mine, "limit": 2, "before_id": page["items"][-1]["id"]}).json()
    assert [row["target_id"] for row in rest["items"]] == boards[:1] and not rest["more"]

    def count(**params):
        return len(owner("GET", "/audit", params={**mine, **params}).json()["items"])

    now = dt.datetime.now(dt.UTC)
    assert count(since=(now - dt.timedelta(minutes=5)).isoformat()) == 3
    assert count(until=(now - dt.timedelta(minutes=5)).isoformat()) == 0
    assert (count(area="dashboards"), count(area="logins")) == (3, 0)
    assert (count(text="board 1"), count(text="100%_X"), count(text="100_%")) == (1, 3, 0)
    owner("GET", "/audit", 422, params={"area": "nothing"})
    owner("GET", "/audit", 422, params={"since": "2026-01-01T00:00:00"})  # of which time zone?
    assert owner.actions == ["log.viewed"]  # reading the log is in the log, once in a while


def test_the_excel_file(person, log):
    owner, member = person(Role.OWNER), person()
    member("POST", "/dashboards", 201, json={"title": "=1+1"})
    answer = owner("GET", "/audit/export.xlsx", params={"user_id": str(member.user.id), "time_zone": "Asia/Baku"})
    book = load_workbook(io.BytesIO(answer.content))
    header, row = book["Activity log"].iter_rows()
    row = dict(zip((cell.value for cell in header), row, strict=True))
    assert (row["Person"].value, row["Action"].value) == (member.user.name, "Dashboard created")
    assert (row["Object"].value, row["Object"].data_type) == ("=1+1", "s")  # a name, not a formula
    at = member.rows[0].at.astimezone(dt.timezone(dt.timedelta(hours=4))).replace(tzinfo=None, microsecond=0)
    assert abs(row["Time"].value - at) < dt.timedelta(seconds=2)
    about = {name.value: value.value for name, value in book["About this file"].iter_rows()}
    assert member.user.email in about["Person"] and about["Entries"] == "1" and about["Complete"] == "yes"
    owner("GET", "/audit/export.xlsx", 422, params={"time_zone": "Mars/Olympus"})
    assert owner.actions == ["log.exported"] and member.user.email in owner.rows[0].details["person"]


# -- it stays as it is ---------------------------------------------------------------------


def test_the_application_cannot_change_the_log(repository):
    for statement in ("UPDATE app.audit_log SET user_name = 'x'", "DELETE FROM app.audit_log", "TRUNCATE app.audit_log",
                      "INSERT INTO app.audit_log (at, user_name, action) VALUES ('2020-01-01', 'x', 'x')",
                      "SELECT app.prune_audit_log(11)", "SELECT app.prune_audit_log(NULL)"):
        with pytest.raises(RunHistoryError), repository.transaction() as conn:
            conn.execute(text(statement))


def test_old_entries_go_and_leave_a_trace(log):
    if not os.environ.get("DATABASE_ADMIN_URL"):
        pytest.skip("only the owner of the database can write an old entry")
    mark = uuid.uuid4().hex
    with psycopg.connect(os.environ["DATABASE_ADMIN_URL"].replace("+psycopg", "")) as conn:
        for months in (11, 13, 40):
            conn.execute("INSERT INTO app.audit_log (at, user_name, action) "
                         "VALUES (now() - make_interval(months => %s), %s, 'logout')", [months, mark])
    assert log.prune(24) >= 1
    assert len(log.list(ActivityFilter(text=mark), limit=9).items) == 2
    assert log.prune(12) == 1
    trace = newest(log, area="platform")
    assert (trace.action, trace.user_name, trace.details["removed"]) == ("log.pruned", "The platform", 1)
    assert log.prune(12) == 0 and newest(log, area="platform").id == trace.id


def test_a_log_that_cannot_be_written_is_an_error_in_the_server_log(client, log, person, caplog):
    class Broken(AuditRepository):
        def add(self, **_):
            raise RunHistoryError("no space left")

    member = person()
    before = client.app.state.activity
    client.app.state.activity = ActivityLog(Broken(log._transaction))
    try:
        member("POST", "/dashboards", 201, json={"title": "Still made"})
    finally:
        client.app.state.activity = before
    assert any(r.levelname == "ERROR" and "dashboard.created" in r.message for r in caplog.records)
