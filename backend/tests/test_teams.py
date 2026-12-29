"""Teams: what one team does is not there for another one, whichever way it is asked for."""

import uuid

import pytest
from fastapi.testclient import TestClient
from logins import cookie

from app.api.deps import enter_team
from app.auth import Role
from app.config import load_settings
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import RunHistoryError
from app.main import create_app
from app.models.enums import RunStatus
from app.teams import FIRST_TEAM, Scope, current_scope, every_team, in_this_scope, working_for

CSV = b"branch,overdue\nNorth,12\nSouth,7\n"


@pytest.fixture(scope="module")
def client(repository):
    with TestClient(create_app(load_settings(access_mode="private", plan_approval=False))) as client:
        client.app.state.run_executor.start = lambda run_id: None  # no AI model here: a started run waits
        yield client


@pytest.fixture(scope="module")
def owner(client):
    return cookie(client, Role.OWNER)


@pytest.fixture(scope="module")
def teams(client, owner):
    """Two teams: A may use one data source, B another one."""
    made = {}
    for letter, datasets in (("A", ["restaurant"]), ("B", ["ecommerce", "bank"])):
        answer = client.post("/teams", headers=owner, json={"name": f"Team {letter} {uuid.uuid4().hex[:8]}", "datasets": datasets})
        assert answer.status_code == 201, answer.text
        made[letter] = answer.json()
    return made


@pytest.fixture(scope="module")
def anna(client, teams):
    return cookie(client, Role.MEMBER, teams["A"]["id"])


@pytest.fixture(scope="module")
def bela(client, teams):
    return cookie(client, Role.MEMBER, teams["B"]["id"])


@pytest.fixture(scope="module")
def work(client, repository, teams, anna):
    """What team A has: an analysis with a run, a dashboard and a file."""
    analysis = client.post("/analyses", headers=anna, json={"brief": "[test] secret of team A", "dataset": "restaurant"}).json()
    dashboard = client.post("/dashboards", headers=anna, json={"title": "[test] board of team A"}).json()
    upload = client.post("/uploads?filename=a.csv", headers=anna, content=CSV).json()
    yield {"analysis_id": analysis["id"], "run_id": analysis["run"]["id"], "dashboard_id": dashboard["id"],
           "upload_id": upload["id"], "card_id": str(uuid.uuid4()), "message_id": "1", "item_id": "1", "export_format": "pdf"}
    with every_team():
        repository.start_run(analysis["run"]["id"])
        repository.finish_run(analysis["run"]["id"], RunStatus.CANCELLED)


def ids(client, path, who):
    answer = client.get(path, headers=who)
    assert answer.status_code == 200, answer.text
    return {item["id"] for item in answer.json()["items"]}


def test_every_list_shows_the_own_team_only(client, work, anna, bela, owner):
    for path, name in (("/analyses", "analysis_id"), ("/runs", "run_id"), ("/dashboards", "dashboard_id"), ("/uploads", "upload_id")):
        assert work[name] in ids(client, path, anna)
        assert ids(client, path, bela) == set()
        assert work[name] not in ids(client, path, owner)  # an owner is in a team too


BODIES = {
    "PATCH /analyses/{analysis_id}": {"title": "x"},
    "PUT /analyses/{analysis_id}/brief": {"brief": "something else"},
    "POST /analyses/{analysis_id}/messages": {"text": "hello there"},
    "POST /runs/{run_id}/approval": {"approved": True},
    "PUT /runs/{run_id}/report/charts": {"charts": [], "base_version": 0},
    "PATCH /dashboards/{dashboard_id}": {"title": "x"},
    "PUT /dashboards/{dashboard_id}/filters": {},
    "POST /dashboards/{dashboard_id}/filtered": {},
    "POST /dashboards/{dashboard_id}/messages": {"text": "hello there"},
    "POST /dashboards/{dashboard_id}/plan/build": {"items": [1]},
    "POST /dashboards/{dashboard_id}/plan": {"brief": "a page with the sales"},
}


def routes_of_one_object(app):
    from fastapi.routing import APIRoute, iter_route_contexts

    for context in iter_route_contexts(app.routes):
        route = context.route
        if isinstance(route, APIRoute) and any(f"{{{name}}}" in context.path for name in (
                "analysis_id", "run_id", "dashboard_id", "upload_id")):
            for method in sorted(route.methods):
                yield method, context.path


def test_no_route_opens_an_object_of_another_team(client, work, bela):
    seen = 0
    for method, path in routes_of_one_object(client.app):
        body = BODIES.get(f"{method} {path}", {})
        if path == "/dashboards/{dashboard_id}/cards":
            body = {"run_id": work["run_id"], "metric": "x"}
        answer = client.request(method, path.format(**work), headers=bela, json=body)
        assert answer.status_code == 404, (method, path, answer.status_code, answer.text)
        seen += 1
    assert seen > 30


def test_an_object_of_another_team_cannot_be_named_in_a_body(client, work, anna, bela):
    """A result for the own dashboard, an analysis for a foreign one, a question about a foreign file."""
    board = client.post("/dashboards", headers=bela, json={"title": "[test] board of team B"}).json()["id"]
    refused = [
        client.post(f"/dashboards/{board}/cards", headers=bela, json={"run_id": work["run_id"], "metric": "x"}),
        client.post("/dashboards/period", headers=bela, json={"run_id": work["run_id"], "metric": "x"}),
        client.post("/analyses", headers=bela, json={"brief": "[test] x y z", "dataset": "ecommerce",
                                                     "dashboard_id": work["dashboard_id"]}),
        client.get(f"/uploads/{work['upload_id']}", headers=anna),
        client.post("/analyses", headers=bela, json={"brief": "[test] x y z", "dataset": work["upload_id"]}),
    ]
    assert [answer.status_code for answer in refused] == [404, 404, 404, 200, 422], [a.text for a in refused]
    assert ids(client, "/analyses", bela) == set()


def test_only_the_data_sources_of_the_team(client, anna, bela, owner):
    assert ids(client, "/datasets", anna) == {"restaurant"}
    assert client.get("/datasets", headers=anna).json()["default"] == "restaurant"
    assert ids(client, "/datasets", bela) == {"ecommerce", "bank"}
    assert ids(client, "/datasets", owner) == {"restaurant", "ecommerce", "bank"}  # the first team: all
    answer = client.post("/analyses", headers=anna, json={"brief": "[test] orders", "dataset": "ecommerce"})
    assert answer.status_code == 422 and "bank" not in answer.text


def test_every_route_with_data_enters_the_team(client):
    """A router that is added without it would show the first team to everybody."""
    from fastapi.routing import APIRoute, iter_route_contexts

    def calls(dependant):
        yield dependant.call
        for sub in dependant.dependencies:
            yield from calls(sub)

    free = ("/auth", "/health", "/users", "/teams", "/audit")  # no rows of a team, or for owners of all teams
    checked = 0
    for context in iter_route_contexts(client.app.routes):
        route = context.route
        if isinstance(route, APIRoute) and not context.path.startswith(free):
            assert enter_team in set(calls(context.dependant)), context.path
            checked += 1
    assert checked > 40


# -- the database itself ---------------------------------------------------------------------------


def test_the_database_hides_the_rows_of_other_teams(repository, teams, work):
    """Even a query that names nobody's team: this is not the WHERE of the application."""
    from sqlalchemy import text

    tables = ("analyses", "runs", "dashboards", "uploads")
    a, b = (Scope(uuid.UUID(teams[letter]["id"])) for letter in "AB")

    def count(scope):
        with working_for(scope), repository.transaction() as conn:
            return [conn.execute(text(f"SELECT count(*) FROM app.{table} WHERE id = :id"), {"id": work[name]}).scalar_one()
                    for table, name in zip(tables, ("analysis_id", "run_id", "dashboard_id", "upload_id"), strict=True)]

    assert count(a) == count(Scope(team_id=None)) == [1, 1, 1, 1]
    assert count(b) == count(Scope()) == [0, 0, 0, 0]
    with working_for(b), pytest.raises(RunHistoryError, match="row-level security"), repository.transaction() as conn:
        conn.execute(text("INSERT INTO app.run_events (run_id, seq, event_type) VALUES (:id, 999, 'x')"), {"id": work["run_id"]})


def test_every_table_with_work_has_the_rule(db_settings):
    """A new table of the app schema has to decide: row-level security, or a reason not to have it."""
    import os

    import psycopg

    url = os.environ.get("DATABASE_ADMIN_URL")
    if not url:
        pytest.skip("DATABASE_ADMIN_URL is not set")
    with psycopg.connect(url) as conn:
        without = {row[0] for row in conn.execute(
            "SELECT relname FROM pg_class WHERE relnamespace = 'app'::regnamespace AND relkind = 'r' AND NOT relrowsecurity")}
    assert without == {
        "teams", "users", "sessions", "user_links", "audit_log",  # for owners
        "checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations",  # the workflow engine only
        "dashboard_snapshots",  # of the first dashboard of the demo; nothing reads it any more
    }


def test_the_platform_itself_works_for_every_team_but_adds_nothing(repository, teams, work):
    with every_team():
        assert work["run_id"] in {str(run.id) for run in repository.list_runs_with_status(RunStatus.PENDING)}
        with pytest.raises(RunHistoryError):  # for whom would it be?
            repository.create_dashboard("[test] nobody's")
    with working_for(Scope(uuid.UUID(teams["B"]["id"]))):
        limit = repository.tokens_used_today()
    assert limit == repository.tokens_used_today()  # one limit for the whole installation


def test_another_team_inside_one_transaction(repository, teams, work):
    a = Scope(uuid.UUID(teams["A"]["id"]))
    with repository.together():
        assert repository.get_run(work["run_id"]) is None
        with working_for(a):
            assert repository.get_run(work["run_id"]) is not None
        assert repository.get_run(work["run_id"]) is None
    with working_for(a), repository.together():
        assert repository.tokens_used_today() >= 0
        assert repository.get_run(work["run_id"]) is not None


# -- the scope ---------------------------------------------------------------------------------------


def test_work_in_another_thread_keeps_its_team():
    from concurrent.futures import ThreadPoolExecutor

    scope = Scope(uuid.uuid4(), frozenset({"x"}))
    with ThreadPoolExecutor(1) as pool:
        with working_for(scope):
            assert pool.submit(in_this_scope(current_scope)).result() == scope
        assert pool.submit(current_scope).result() == Scope()  # and leaves nothing behind
    assert current_scope() == Scope()


def test_a_template_of_a_file_is_not_shared_between_teams():
    class Store:
        def get_upload(self, upload_id):
            return None if current_scope() == Scope() else object()

    catalog = DatasetCatalog([], lambda template: None)
    catalog.attach_uploads(Store())
    catalog._file_templates[(Scope(uuid.UUID(int=5)).database_setting, "file_1")] = "template"
    with working_for(Scope(uuid.UUID(int=5))):
        assert catalog.get("file_1") == "template"
    with pytest.raises(UnknownDatasetError):
        catalog.get("file_1")
    catalog.forget("file_1")
    assert not catalog._file_templates


# -- the owner arranges it -----------------------------------------------------------------------------


def test_teams_are_for_owners(client, teams, bela):
    assert client.get("/teams", headers=bela).status_code == 403
    assert client.put(f"/teams/{teams['A']['id']}", headers=bela, json={"name": "x", "datasets": None}).status_code == 403


def test_a_team_is_changed(client, owner):
    name = f"Risk {uuid.uuid4().hex[:8]}"
    team = client.post("/teams", headers=owner, json={"name": name, "datasets": []}).json()
    assert (team["name"], team["datasets"], team["people"]) == (name, [], 0)
    who = cookie(client, Role.VIEWER, team["id"])
    assert ids(client, "/datasets", who) == set()
    assert client.post("/teams", headers=owner, json={"name": name.upper(), "datasets": []}).status_code == 409
    assert client.put(f"/teams/{team['id']}", headers=owner, json={"name": name, "datasets": ["weather"]}).status_code == 422
    assert client.put(f"/teams/{uuid.uuid4()}", headers=owner, json={"name": "x", "datasets": []}).status_code == 404
    changed = client.put(f"/teams/{team['id']}", headers=owner, json={"name": f"{name} 2", "datasets": ["bank"]}).json()
    assert (changed["name"], changed["datasets"], changed["people"]) == (f"{name} 2", ["bank"], 1)
    assert ids(client, "/datasets", who) == {"bank"}  # at once
    listed = client.get("/teams", headers=owner).json()
    assert listed["items"][0]["id"] == str(FIRST_TEAM) and changed in listed["items"]
    assert {dataset["id"] for dataset in listed["datasets"]} == {"restaurant", "ecommerce", "bank"}
    [entry] = [e for e in client.get("/audit?area=people", headers=owner).json()["items"] if e["target_id"] == team["id"]
               and e["action"] == "team.changed"]
    assert entry["details"] == {"name": f"{name} → {name} 2", "data_sources": "none → bank"}


def test_a_person_moves_to_another_team(client, owner, teams, work):
    invited = client.post("/users", headers=owner, json={
        "email": f"{uuid.uuid4().hex}@test.example", "name": "New", "role": "member", "team_id": teams["B"]["id"]}).json()["user"]
    assert (invited["team_id"], invited["team_name"]) == (teams["B"]["id"], teams["B"]["name"])
    assert "team_datasets" not in invited
    moved = client.patch(f"/users/{invited['id']}", headers=owner, json={"team_id": teams["A"]["id"]}).json()
    assert moved["team_name"] == teams["A"]["name"]
    assert client.patch(f"/users/{invited['id']}", headers=owner, json={"team_id": str(uuid.uuid4())}).status_code == 422
