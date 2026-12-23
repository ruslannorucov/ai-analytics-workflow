"""The daily refresh and its insights: real queries on the restaurant demo, a fake LLM.

The demo of the tests ends on 2026-11-30. The analyses here say that their data ended a month
earlier, so their refresh finds one new month.
"""

import datetime as dt
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.agents.analysis import profile, to_dataframe
from app.api.deps import get_dashboard_refresher
from app.config import load_settings
from app.dashboards import CardChange, CardNotPossibleError, DashboardRefresher, DashboardService
from app.dashboards.cards import read_cards
from app.dashboards.context import read_dashboard
from app.dashboards.insights import CardText, DashboardInsights, _incomplete
from app.datasource import DataSourceConnectionError
from app.llm import LlmCallError
from app.main import create_app
from app.models.agent_outputs import (
    ChartSpec,
    InsightOutput,
    OrchestratorOutput,
    QueryOutput,
    SqlAnalysisOutput,
    SqlAnalysisResult,
)
from app.models.enums import RunStatus, StepStatus
from fakes import FakeLlm
from logins import cookie
from test_reports import PLAN, REPORT

OCT_31 = dt.date(2026, 10, 31)
MONTHLY = """SELECT date_trunc('month', order_date)::date AS month, sum(net_sales) AS net_sales
FROM restaurant_analytics.orders
WHERE status = 'completed' AND order_date >= '2026-08-01' AND order_date < '2026-11-01'
GROUP BY 1 ORDER BY 1"""
CHART = ChartSpec(query="Sales by month", type="line", x="month", y=["net_sales"],
                  title="Sales fell in October", caption="October is the lowest month.")
NUMBER = "q1_net_sales_latest"


@pytest.fixture
def analysed(repository, datasets):
    """A finished analysis whose results are those of its SQL on the restaurant demo."""
    def run_of(sql=MONTHLY, question="[test] Monthly sales of the last three months", data_end=OCT_31,
               dataset="restaurant", chart=CHART):
        result = datasets.data_source("restaurant").execute_query(sql)
        analysis = SqlAnalysisResult(queries=[QueryOutput.from_query_result(chart.query, result)],
                                     metrics=profile("q1", to_dataframe(result))[0])
        _, run = repository.create_analysis(question, "test-model", dataset)
        if data_end:
            repository.append_event(run.id, "log", "orchestrator", {
                "level": "info", "message": f"The data covers 2025-12-01 to {data_end} (the latest day with data is {data_end})."})
        for output in (
            OrchestratorOutput(status="completed", summary="Plan.", next_action="continue", payload=PLAN),
            SqlAnalysisOutput(status="completed", summary="Ran.", next_action="continue", payload=analysis),
            InsightOutput(status="completed", summary="Done.", next_action="stop",
                          payload=REPORT.model_copy(update={"charts": [chart]})),
        ):
            step = repository.start_step(run.id, output.agent.value)
            repository.finish_step(step.id, StepStatus.COMPLETED, output=output.model_dump(mode="json"))
        return repository.finish_run(run.id, RunStatus.COMPLETED)

    return run_of


@pytest.fixture
def dashboards(repository, datasets):
    return DashboardService(repository, datasets)


@pytest.fixture
def refresher(db_settings, repository, datasets):
    def of(*answers):
        llm = FakeLlm({"DashboardInsights": list(answers)})
        made = DashboardRefresher(db_settings, repository, datasets, llm_factory=lambda model, budget: llm)
        made.llm = llm
        return made

    return of


def insights(*texts):
    return DashboardInsights(cards=[CardText(card=f"card {n}", **text) for n, text in enumerate(texts, start=1)])


def months(card):
    return [row["month"] for row in card.query.rows_for_charts]


# -- the numbers -------------------------------------------------------------------------------------


def test_the_refresh_moves_the_period_and_keeps_what_was_added(dashboards, repository, refresher, analysed):
    run = analysed()
    created = dashboards.create("Sales", run.id, chart=CHART)
    dashboards.add_card(created.id, run.id, metric=NUMBER)
    before = dashboards.view(created.id)
    assert before.refresh_due and before.refreshed_at is None and not before.insights_due
    number, chart = before.cards
    assert (chart.period.mode, str(chart.period.start), str(chart.period.end)) == ("rolling", "2026-08-01", "2026-10-31")
    assert (str(chart.period.next.data_end), str(chart.period.next.start)) == ("2026-11-30", "2026-09-01")

    r = refresher()
    assert r.refresh(created.id) == 0
    after = dashboards.view(created.id)
    new_number, new_chart = after.cards
    assert months(chart) == ["2026-08-01", "2026-09-01", "2026-10-01"]
    assert months(new_chart) == ["2026-09-01", "2026-10-01", "2026-11-01"]
    assert (str(new_chart.period.start), str(new_chart.period.end)) == ("2026-09-01", "2026-11-30")
    assert "2026-12-01" in new_chart.query.sql and new_chart.data_at > chart.data_at
    assert new_number.metric.value == new_chart.query.rows_for_charts[-1]["net_sales"] != number.metric.value
    assert "2026-11-01" in new_number.metric.description and new_number.query.rows_for_charts == []
    assert new_chart.chart.caption == ""  # "October is the lowest month" was about the old numbers

    assert not after.refresh_due and after.insights_due and after.refreshed_at
    assert after.updated_at == before.updated_at  # the list of dashboards keeps its order
    assert [c.content for c in repository.list_dashboard_cards(created.id)][0]["chart"]["title"] == CHART.title
    assert dashboards.results(created.id, run.analysis_id).items[0].charts[0].added  # still the same result
    assert r.llm.calls == []  # numbers need no AI


def test_a_fresh_card_is_not_refreshed_again(dashboards, repository, refresher, analysed, monkeypatch):
    created = dashboards.create("Sales", analysed().id, chart=CHART)
    r = refresher()
    r.refresh(created.id)
    first = dashboards.view(created.id).refreshed_at
    r.refresh(created.id)
    assert dashboards.view(created.id).refreshed_at == first
    r.refresh(created.id, force=True)
    assert dashboards.view(created.id).refreshed_at > first


def test_only_one_refresh_runs_at_a_time(dashboards, repository, refresher, analysed):
    created = dashboards.create("Sales", analysed().id, chart=CHART)
    assert repository.claim_dashboard_refresh(created.id, stale_minutes=10)
    refresher().refresh(created.id)
    assert dashboards.view(created.id).refreshed_at is None
    assert repository.claim_dashboard_refresh(created.id, stale_minutes=0)  # the other one died
    repository.end_dashboard_refresh(created.id)
    refresher().refresh(created.id)
    assert dashboards.view(created.id).refreshed_at


def test_a_past_period_stays_unless_a_person_says_otherwise(dashboards, refresher, analysed):
    run = analysed(question="[test] Sales August to October 2026", data_end=dt.date(2026, 11, 20))
    created = dashboards.create("Past", run.id, chart=CHART)
    [card] = created.cards
    assert (card.period.mode, card.period.can_roll, created.refresh_due) == ("fixed", True, False)
    refresher().refresh(created.id, force=True)
    assert dashboards.view(created.id).refreshed_at is None

    changed = dashboards.edit(created.id, cards=[CardChange(id=card.id, period="rolling")])
    assert changed.cards[0].period.mode == "rolling" and changed.refresh_due
    refresher().refresh(created.id)
    assert months(dashboards.view(created.id).cards[0])[-1] == "2026-11-01"
    fixed = dashboards.edit(created.id, cards=[CardChange(id=card.id, period="fixed")])
    assert fixed.cards[0].period.mode == "fixed" and months(fixed.cards[0])[-1] == "2026-11-01"  # stays as it is now


def test_the_choice_can_be_made_when_a_card_is_added(dashboards, repository, analysed):
    run = analysed()
    assert dashboards.period_of(run.id, chart=CHART).mode == "rolling"
    kept = dashboards.create("Kept", run.id, chart=CHART, period="fixed")
    assert kept.cards[0].period.mode == "fixed"
    default = dashboards.create("Default", run.id, chart=CHART, period="rolling")
    assert repository.list_dashboard_cards(default.id)[0].edit is None


def test_what_cannot_roll_says_why(dashboards, refresher, analysed):
    named = analysed(MONTHLY.replace("AS net_sales", "AS sales_2026"),
                     chart=CHART.model_copy(update={"y": ["sales_2026"]}))
    file = analysed(dataset="file_0123456789ab")
    with pytest.raises(CardNotPossibleError, match="kept up to date"):
        dashboards.create("No", file.id, chart=CHART, period="rolling")
    created = dashboards.create("Fixed", file.id, chart=CHART)
    dashboards.add_card(created.id, named.id, chart=CHART.model_copy(update={"y": ["sales_2026"]}))
    cards = dashboards.view(created.id).cards
    assert [(c.period.can_roll, c.period.mode) for c in cards] == [(False, "fixed")] * 2
    assert "removed" in cards[0].period.why and "sales_2026" in cards[1].period.why
    with pytest.raises(CardNotPossibleError, match="kept up to date"):
        dashboards.edit(created.id, cards=[CardChange(id=cards[0].id, period="rolling")])


def test_a_run_that_did_not_say_how_new_its_data_was_stays(dashboards, analysed):
    [card] = dashboards.create("Old run", analysed(data_end=None).id, chart=CHART).cards
    assert (card.period.mode, card.period.can_roll) == ("fixed", True)


def test_a_failed_card_keeps_its_numbers_and_the_others_go_on(dashboards, repository, refresher, analysed, datasets):
    good = analysed()
    # Its data ends in the demo's first month, so that the moved query finds one month only: no chart.
    broken = analysed(MONTHLY.replace("status = 'completed'", "status = 'completed' AND order_date < '2026-11-01'")
                      .replace("order_date >= '2026-08-01'", "order_date >= '2025-12-01'"),
                      data_end=dt.date(2025, 12, 31))
    created = dashboards.create("Two", good.id, chart=CHART)
    dashboards.add_card(created.id, broken.id, chart=CHART.model_copy(update={"title": "Broken"}))
    ok, bad = dashboards.view(created.id).cards
    assert refresher().refresh(created.id, force=True) == 1
    after = dashboards.view(created.id)
    assert months(after.cards[0]) != months(ok) and after.cards[0].refresh_error is None
    assert months(after.cards[1]) == months(bad) and "cannot be drawn" in after.cards[1].refresh_error
    assert after.cards[1].data_at == bad.data_at
    assert not after.refresh_due  # not at every visit: again in an hour


def test_a_source_that_is_down_is_asked_once(dashboards, refresher, analysed, datasets, monkeypatch):
    run = analysed()
    created = dashboards.create("Down", run.id, chart=CHART)
    dashboards.add_card(created.id, run.id, metric=NUMBER)
    asked = []

    def down(sql, cancel=None):
        asked.append(sql)
        raise DataSourceConnectionError("host db.internal refused")

    monkeypatch.setattr(datasets.data_source("restaurant"), "execute_query", down)
    assert refresher().refresh(created.id) == 2
    errors = [c.refresh_error for c in dashboards.view(created.id).cards]
    assert len(asked) == 1 and all("not reachable" in e and "db.internal" not in e for e in errors)


def test_an_edit_survives_the_refresh(dashboards, refresher, analysed):
    created = dashboards.create("Sales", analysed().id, chart=CHART)
    bars = CHART.model_copy(update={"type": "bar", "title": "My title"})
    dashboards.edit(created.id, cards=[CardChange(id=created.cards[0].id, chart=bars)])
    r = refresher(insights({"insight": "Stable.", "title": "Sales by month"}))
    r.refresh(created.id)
    r.write_insights(created.id)
    [card] = dashboards.view(created.id).cards
    assert (card.chart.type, card.chart.title) == ("bar", "My title") and months(card)[-1] == "2026-11-01"


# -- the insights ---------------------------------------------------------------------------------------


@pytest.fixture
def refreshed(dashboards, refresher, analysed):
    """A chart and a number with new numbers, nothing written about them yet."""
    run = analysed()
    created = dashboards.create("Sales", run.id, chart=CHART)
    dashboards.add_card(created.id, run.id, metric=NUMBER)
    refresher().refresh(created.id)
    return dashboards.view(created.id)


def test_one_call_writes_all_insights_from_computed_numbers(dashboards, repository, refresher, refreshed):
    number, chart = refreshed.cards
    value = f"{number.metric.value:,.0f}"
    used = repository.tokens_used_today()
    r = refresher(insights({"insight": f"November sales are {value} AZN."},
                           {"insight": f"November reached {value} AZN.", "title": "Sales by month"}))
    assert r.write_insights(refreshed.id) is None
    [call] = r.llm.calls
    assert "## card 1: key number" in call["user"] and "the value before, with data up to 2026-10-31" in call["user"]
    assert "change of net_sales from 2026-10-01 to 2026-11-01" in call["user"]
    assert "Covers: 2026-09-01 to 2026-11-30" in call["user"]
    after = dashboards.view(refreshed.id)
    assert [c.insight for c in after.cards] == [f"November sales are {value} AZN.", f"November reached {value} AZN."]
    assert after.cards[1].chart.title == "Sales by month"  # "Sales fell in October" is not true any more
    assert not after.insights_due and repository.tokens_used_today() == used + 120
    assert r.write_insights(refreshed.id, force=True) is None and len(r.llm.calls) == 1  # nothing changed: no call


def test_an_invented_number_is_not_shown(dashboards, refresher, refreshed):
    r = refresher(insights({"insight": "Sales grew by 47.5%."}, {"insight": "The net_sales are stable.", "title": "Up 12% in 2026"}))
    r.write_insights(refreshed.id)
    after = dashboards.view(refreshed.id)
    assert [c.insight for c in after.cards] == [None, "The net sales are stable."]  # no column names
    assert after.cards[1].chart.title == CHART.title  # a title with a number would be wrong tomorrow
    assert not after.insights_due


def test_an_insight_goes_with_the_numbers_it_is_about(dashboards, repository, refresher, refreshed):
    refresher(insights({"insight": "One."}, {"insight": "Two."})).write_insights(refreshed.id)
    card = next(c for c in repository.list_dashboard_cards(refreshed.id) if c.kind == "chart")
    result = {**card.result, "query": {**card.result["query"], "sample_rows": card.result["query"]["sample_rows"][:2]}}
    repository.save_card_result(card.id, result)
    assert [c.insight for c in dashboards.view(refreshed.id).cards] == ["One.", None]


def test_a_brief_asks_for_an_insight_too(dashboards, repository, refresher, analysed):
    created = dashboards.create("Kept", analysed().id, chart=CHART, period="fixed")
    assert refresher().write_insights(created.id) is None  # the analysis explained its own numbers
    changed = dashboards.edit(created.id, cards=[CardChange(id=created.cards[0].id, brief="Name the best month")])
    assert changed.insights_due and changed.cards[0].chart.caption == CHART.caption
    r = refresher(insights({"insight": "August was the best month."}))
    r.write_insights(created.id)
    assert "Brief: Name the best month" in r.llm.calls[0]["user"]
    [card] = dashboards.view(created.id).cards
    assert (card.insight, card.chart.caption) == ("August was the best month.", "")
    # Saving another change does not make the texts of the insight the person's own.
    bars = card.chart.model_copy(update={"type": "bar"})
    dashboards.edit(created.id, cards=[CardChange(id=card.id, chart=bars, brief="")])
    dashboards.edit(created.id, cards=[CardChange(id=card.id, chart=bars.model_copy(update={"type": "line"}))])
    dashboards.edit(created.id, cards=[CardChange(id=card.id, period="rolling")])
    assert repository.list_dashboard_cards(created.id)[0].edit is None


def test_a_failed_call_says_why_and_is_tried_again_later(dashboards, repository, refresher, refreshed):
    r = refresher(LlmCallError("The model is overloaded."))
    assert r.write_insights(refreshed.id) == "The model is overloaded."
    assert not dashboards.view(refreshed.id).insights_due  # not at every visit
    waits = dt.datetime.now(dt.UTC) - repository.get_dashboard(refreshed.id).insights_at
    assert dt.timedelta(hours=10) < waits < dt.timedelta(hours=12)
    r = refresher(insights({"insight": "One."}, {"insight": "Two."}))
    assert r.write_insights(refreshed.id, force=True) is None
    assert dashboards.view(refreshed.id).cards[0].insight == "One."


def test_an_incomplete_month_is_named(repository, datasets, refreshed):
    card = next(c for c in repository.list_dashboard_cards(refreshed.id) if c.kind == "chart")
    [read] = read_cards([card], repository, datasets)
    read = replace(read, result=read.result.model_copy(update={"data_end": dt.date(2026, 12, 5)}))
    assert "December 2026 is incomplete" in _incomplete(read, dt.date(2026, 12, 5))
    assert _incomplete(read, dt.date(2026, 11, 30)) is None  # the chart ends with a full month


def test_the_chat_knows_the_insight(dashboards, repository, datasets, refresher, refreshed):
    refresher(insights({"insight": "One."}, {"insight": "Quiet month."})).write_insights(refreshed.id)
    text = read_dashboard(dashboards.view(refreshed.id), repository, datasets).text
    assert "Note under it, about these numbers: Quiet month." in text and "covers 2026-09-01 to 2026-11-30" in text


# -- the endpoints -----------------------------------------------------------------------------------------


def test_a_visitor_gets_the_due_refresh_but_cannot_force_one(db_settings, repository, datasets, analysed):
    run = analysed()
    app = create_app(load_settings(access_mode="public_view"))
    llm = FakeLlm({"DashboardInsights": [insights({"insight": "Stable."})]})
    app.dependency_overrides[get_dashboard_refresher] = lambda: DashboardRefresher(
        db_settings, repository, datasets, llm_factory=lambda model, budget: llm)
    card = {"run_id": str(run.id), "chart": CHART.model_dump(mode="json")}
    with TestClient(app) as client:
        code = cookie(client)
        period = client.post("/dashboards/period", json=card)
        assert period.status_code == 200 and period.json()["mode"] == "rolling"
        assert client.post("/dashboards/period", json={"run_id": str(run.id), "metric": "q9_x"}).status_code == 422
        made = client.post("/dashboards", json={"title": "Sales", "card": card}, headers=code).json()
        url = f"/dashboards/{made['id']}"
        refreshed = client.post(f"{url}/refresh").json()
        assert refreshed["insights_due"] and not refreshed["refresh_due"]
        written = client.post(f"{url}/insights").json()
        assert written["error"] is None and written["dashboard"]["cards"][0]["insight"] == "Stable."
        for action in ("refresh", "insights"):
            assert client.post(f"{url}/{action}?force=true").status_code == 401
            assert client.post(f"{url}/{action}?force=true", headers=code).status_code == 200
        assert client.post(f"/dashboards/{run.id}/refresh").status_code == 404
