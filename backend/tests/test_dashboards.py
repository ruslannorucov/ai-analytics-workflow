"""Dashboards built from analyses: the real run history, recorded results, no LLM."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.dashboards import CardContent, CardNotPossibleError, DashboardService, service
from app.dashboards.layout import arrange
from app.history import (
    DashboardCardExistsError,
    DashboardFullError,
    DashboardNotFoundError,
    RunNotFoundError,
)
from app.main import create_app
from app.models.agent_outputs import ChartSpec, InsightOutput, Metric, OrchestratorOutput, SqlAnalysisOutput
from app.models.enums import RunStatus, StepStatus
from app.reports import ReportEditError, ReportNotAvailableError
from test_chat import finished_analysis
from test_reports import ANALYSIS, PLAN, QUERY, REPORT

LINE = ChartSpec(query=QUERY.purpose, type="line", x="month", y=["late_pct"], title="Late deliveries by month")
BARS = LINE.model_copy(update={"type": "bar", "title": "The same as bars"})
NUMBER = "q1_late_pct_max"


@pytest.fixture
def dashboards(repository, datasets):
    return DashboardService(repository, datasets)


@pytest.fixture
def run(repository):
    return finished_analysis(repository)[1]


def result_of(repository, dataset, brief="[test] Sales plan by month"):
    """A finished analysis on another data source."""
    _, run = repository.create_analysis(brief, "test-model", dataset)
    for output in (
        OrchestratorOutput(status="completed", summary="Plan.", next_action="continue", payload=PLAN),
        SqlAnalysisOutput(status="completed", summary="Ran.", next_action="continue", payload=ANALYSIS),
        InsightOutput(status="completed", summary="Done.", next_action="stop", payload=REPORT),
    ):
        step = repository.start_step(run.id, output.agent.value)
        repository.finish_step(step.id, StepStatus.COMPLETED, output=output.model_dump(mode="json"))
    return repository.finish_run(run.id, RunStatus.COMPLETED)


# -- the places of the cards ---------------------------------------------------------------------


def test_code_places_the_cards():
    number = CardContent(metric=Metric(name="total", value=1))
    line, bars = CardContent(chart=LINE), CardContent(chart=BARS)
    ranking = CardContent(chart=LINE.model_copy(update={"type": "hbar"}))
    assert arrange([bars, number, line, ranking, number]) == [
        (1, "number"), (4, "number"), (2, "wide"), (0, "half"), (3, "half")]
    assert arrange([bars, ranking, bars]) == [(0, "half"), (1, "half"), (2, "wide")]  # no hole beside the last one
    assert arrange([bars]) == [(0, "wide")]
    assert arrange([]) == []


# -- cards ------------------------------------------------------------------------------------------


def test_a_chart_card_keeps_the_rows_and_the_sql(dashboards, repository, run):
    dashboard = dashboards.create("Deliveries")
    assert dashboard.cards == []
    dashboards.add_card(dashboard.id, run.id, chart=LINE)
    [card] = dashboards.view(dashboard.id).cards
    assert (card.kind, card.size, card.chart, card.metric) == ("chart", "wide", LINE, None)
    assert card.query.sql == QUERY.sql and card.query.rows_for_charts == QUERY.sample_rows
    assert (card.run_id, card.analysis_id) == (run.id, run.analysis_id)
    assert card.analysis_title == repository.get_analysis(run.analysis_id).title
    assert card.data_at == repository.get_run(run.id).finished_at


def test_a_number_card_keeps_the_sql_it_was_computed_from(dashboards, run):
    dashboard = dashboards.create("Deliveries", run.id, metric=NUMBER)
    [card] = dashboard.cards
    assert (card.kind, card.size, card.chart) == ("number", "number", None)
    assert (card.metric.value, card.metric.unit) == (21.4, "%")
    assert card.query.sql == QUERY.sql and card.query.rows_for_charts == []


def test_one_dashboard_holds_results_of_different_sources(dashboards, repository, run):
    dashboard = dashboards.create("Everything", run.id, chart=BARS)
    restaurant = result_of(repository, "restaurant")
    removed_file = result_of(repository, "file_0123456789ab")
    dashboards.add_card(dashboard.id, restaurant.id, chart=BARS)
    dashboards.add_card(dashboard.id, removed_file.id, metric=NUMBER)
    cards = dashboards.view(dashboard.id).cards
    assert [(c.dataset, c.dataset_name, c.size) for c in cards] == [
        ("file_0123456789ab", "Uploaded file (removed)", "number"),
        ("ecommerce", "Olist e-commerce", "half"),
        ("restaurant", "Restaurant demo", "half"),
    ]


def test_a_card_does_not_change_with_its_analysis(dashboards, repository, run):
    dashboard = dashboards.create("Deliveries", run.id, chart=LINE)
    repository.add_report_edit(run.id, [BARS.model_dump(mode="json")], "panel", 0)
    repository.hide_analysis(run.analysis_id)
    [card] = dashboards.view(dashboard.id).cards
    assert card.chart == LINE and card.query.rows_for_charts == QUERY.sample_rows
    assert card.analysis_title is None  # deleted: nothing to open any more


def test_the_same_result_is_added_once(dashboards, run):
    dashboard = dashboards.create("Deliveries", run.id, chart=LINE)
    with pytest.raises(DashboardCardExistsError):
        dashboards.add_card(dashboard.id, run.id, chart=LINE)
    dashboards.add_card(dashboard.id, run.id, chart=BARS)
    dashboards.create("Another one", run.id, chart=LINE)  # a chart can be on several dashboards
    assert len(dashboards.view(dashboard.id).cards) == 2


def test_only_recorded_results_can_be_added(dashboards, repository, run):
    dashboard = dashboards.create("Deliveries")
    with pytest.raises(ReportEditError, match="no query"):
        dashboards.add_card(dashboard.id, run.id, chart=LINE.model_copy(update={"query": "Invented"}))
    with pytest.raises(CardNotPossibleError, match="no number"):
        dashboards.add_card(dashboard.id, run.id, metric="q1_invented")
    with pytest.raises(RunNotFoundError):
        dashboards.add_card(dashboard.id, uuid.uuid4(), chart=LINE)
    _, unfinished = repository.create_analysis("[test] Not started", "test-model")
    with pytest.raises(ReportNotAvailableError):
        dashboards.add_card(dashboard.id, unfinished.id, chart=LINE)
    assert dashboards.view(dashboard.id).cards == []


def test_a_dashboard_is_not_created_without_its_first_card(dashboards, run):
    before = [d.id for d in dashboards.summaries()]
    with pytest.raises(CardNotPossibleError):
        dashboards.create("Never", run.id, metric="q1_invented")
    assert [d.id for d in dashboards.summaries()] == before


def test_a_full_dashboard_says_so(dashboards, run, monkeypatch):
    monkeypatch.setattr(service, "MAX_CARDS", 1)
    dashboard = dashboards.create("Small", run.id, chart=LINE)
    with pytest.raises(DashboardFullError, match="at most 1"):
        dashboards.add_card(dashboard.id, run.id, chart=BARS)


def test_remove_a_card_and_add_another(dashboards, repository, run):
    dashboard = dashboards.create("Deliveries", run.id, chart=LINE)
    dashboards.add_card(dashboard.id, run.id, chart=BARS)
    other = dashboards.create("Other")
    line, _ = dashboards.view(dashboard.id).cards
    with pytest.raises(DashboardNotFoundError):
        dashboards.remove_card(other.id, line.id)
    dashboards.remove_card(dashboard.id, line.id)
    dashboards.add_card(dashboard.id, run.id, metric=NUMBER)
    assert [c.kind for c in dashboards.view(dashboard.id).cards] == ["number", "chart"]
    assert repository.get_run(run.id) is not None


def test_the_list_shows_the_last_changed_first(dashboards, run):
    first, second = dashboards.create("First"), dashboards.create("Second")
    dashboards.add_card(first.id, run.id, chart=LINE)
    assert [(d.id, d.card_count) for d in dashboards.summaries()[:2]] == [(first.id, 1), (second.id, 0)]
    dashboards.hide(first.id)
    assert first.id not in [d.id for d in dashboards.summaries()]
    for use in (dashboards.view, dashboards.hide, lambda i: dashboards.rename(i, "x"),
                lambda i: dashboards.add_card(i, run.id, chart=LINE)):
        with pytest.raises(DashboardNotFoundError):
            use(first.id)


# -- the API ------------------------------------------------------------------------------------------


def test_dashboard_api(db_settings, run):
    code = {"X-Access-Code": "open-sesame"}
    chart = {"run_id": str(run.id), "chart": LINE.model_dump(mode="json")}
    number = {"run_id": str(run.id), "metric": NUMBER}
    with TestClient(create_app(load_settings(demo_access_code="open-sesame"))) as client:
        assert client.post("/dashboards", json={"title": "Sales"}).status_code == 401
        assert client.post("/dashboards", json={"title": "  "}, headers=code).status_code == 422
        created = client.post("/dashboards", json={"title": " Branch   sales ", "card": chart}, headers=code)
        assert created.status_code == 201
        url = created.headers["Location"]
        assert created.json()["title"] == "Branch sales" and len(created.json()["cards"]) == 1

        assert client.post(f"{url}/cards", json=number).status_code == 401
        added = client.post(f"{url}/cards", json=number, headers=code)
        assert added.status_code == 201
        assert client.post(f"{url}/cards", json=number, headers=code).status_code == 409
        assert client.post(f"{url}/cards", json={**chart, **number}, headers=code).status_code == 422
        assert client.post(f"{url}/cards", json={**number, "metric": "q9_x"}, headers=code).status_code == 422
        missing = {**number, "run_id": str(uuid.uuid4())}
        assert client.post(f"{url}/cards", json=missing, headers=code).status_code == 404

        page = client.get(url).json()  # reading needs no code
        assert [c["size"] for c in page["cards"]] == ["number", "wide"]
        assert page["cards"][1]["query"]["sample_rows"] == QUERY.sample_rows
        assert client.get("/dashboards").json()["items"][0] == {
            "id": page["id"], "title": "Branch sales", "card_count": 2, "updated_at": page["updated_at"]}

        card = f"{url}/cards/{added.json()['id']}"
        assert client.delete(card).status_code == 401
        assert client.delete(card, headers=code).status_code == 204
        assert client.delete(card, headers=code).status_code == 404
        assert client.patch(url, json={"title": "Sales"}, headers=code).json()["title"] == "Sales"
        assert client.delete(url, headers=code).status_code == 204
        assert client.get(url).status_code == 404
        assert client.get("/dashboards/restaurant_overview").status_code == 422  # the fixed one is gone
