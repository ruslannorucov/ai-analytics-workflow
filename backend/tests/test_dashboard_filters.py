"""Filters of a dashboard on real queries of the restaurant demo (its data ends on 2026-11-30) and of a file."""

import uuid

import pytest
from fakes import FakeLlm
from fastapi.testclient import TestClient

from app.agents.analysis import profile, to_dataframe
from app.config import load_settings
from app.dashboards import ActiveFilters, CardChange, DashboardChat, DashboardFilters, DashboardService, Filters
from app.dashboards.agent import DashboardDecision
from app.dashboards.cards import names_other_days
from app.dashboards.models import CardContent
from app.datasets import DatasetCatalog
from app.main import create_app
from app.models.agent_outputs import ChartSpec, QueryOutput
from app.models.enums import RunStatus
from app.uploads.store import prepare_upload
from logins import cookie
from test_dashboard_refresh import (  # noqa: F401  (fixtures)
    CHART,
    MONTHLY,
    NUMBER,
    analysed,
    dashboards,
    insights,
    months,
    refresher,
)

BY_BRANCH = """SELECT branch, sum(net_sales) AS net_sales FROM restaurant_analytics.orders
WHERE status = 'completed' AND order_date >= '2026-08-01' AND order_date < '2026-11-01' GROUP BY 1 ORDER BY 1"""
BRANCHES = ChartSpec(query="Sales by branch", type="bar", x="branch", y=["net_sales"], title="Sales by branch")
BY_SOURCE = """SELECT source, count(*) AS bookings FROM restaurant_analytics.reservations
WHERE reservation_date >= '2026-08-01' AND reservation_date < '2026-11-01' GROUP BY 1 ORDER BY 1"""
SOURCES = ChartSpec(query="Bookings", type="bar", x="source", y=["bookings"], title="Bookings by source")

KHATAI = {"field": "branch", "values": ["Khatai"]}
DELIVERY = {"field": "channel", "values": ["delivery"]}
LAST_WEEK = {"preset": "last_7_days"}


@pytest.fixture
def filters(dashboards, datasets):
    made = DashboardFilters(dashboards, datasets)
    yield made
    made.close()


@pytest.fixture
def board(dashboards, analysed):
    """Sales by month, sales by branch and bookings by source."""
    created = dashboards.create("Filters", analysed().id, chart=CHART)
    dashboards.add_card(created.id, analysed(BY_BRANCH, chart=BRANCHES).id, chart=BRANCHES)
    dashboards.add_card(created.id, analysed(BY_SOURCE, chart=SOURCES).id, chart=SOURCES)
    return created.id


def active(cards=None, click=None, **filters):
    return ActiveFilters.model_validate({"filters": filters, "cards": cards or {}, "click": click})


def rows(card):
    return card.query.rows_for_charts


def truth(datasets, where, columns="round(sum(net_sales), 2)", view="orders"):
    return datasets.data_source("restaurant").execute_query(
        f"SELECT {columns} FROM restaurant_analytics.{view} WHERE {where}").rows


# -- looking through filters ---------------------------------------------------------------------------


def test_a_field_filters_the_cards_that_have_it(filters, dashboards, board, datasets):
    before = dashboards.view(board)
    view = filters.view(board, active(fields=[DELIVERY]))
    month, branch, source = view.cards
    assert [f.label for f in month.filtered.fields] == ["Channel"] and month.filtered.skipped == []
    for card in (month, branch):
        [[expected]] = truth(datasets, "status = 'completed' AND channel = 'delivery' "
                                       f"AND order_date BETWEEN '{card.period.start}' AND '{card.period.end}'")
        assert sum(row["net_sales"] for row in rows(card)) == pytest.approx(float(expected))
    [skipped] = source.filtered.skipped
    assert (skipped.label, skipped.why) == ("Channel", "Its data does not have this field.")
    assert rows(source) == rows(before.cards[2]) and source.period == before.cards[2].period
    assert dashboards.view(board) == before  # nothing is stored
    assert not view.refresh_due and not view.insights_due


def test_a_period_replaces_that_of_every_card(filters, board, datasets):
    view = filters.view(board, active(date=LAST_WEEK, fields=[KHATAI]))
    for card in view.cards:
        assert (str(card.period.start), str(card.period.end)) == ("2026-11-24", "2026-11-30")
    month, branch, source = view.cards
    assert months(month) == ["2026-11-01"] and [row["branch"] for row in rows(branch)] == ["Khatai"]
    [[sales]] = truth(datasets, "status = 'completed' AND branch = 'Khatai' AND order_date >= '2026-11-24'")
    assert rows(month)[0]["net_sales"] == rows(branch)[0]["net_sales"] == pytest.approx(float(sales))
    [[bookings]] = truth(datasets, "branch = 'Khatai' AND reservation_date BETWEEN '2026-11-24' AND '2026-11-30'", "count(*)",
                         "reservations")
    assert sum(row["bookings"] for row in rows(source)) == bookings
    assert month.chart.title == "Net sales by month"  # "Sales fell in October" is not about these days
    assert branch.chart.title == BRANCHES.title and month.insight is None


@pytest.mark.parametrize("date, period, where", [
    ({"last": 4, "unit": "week"}, ("2026-11-03", "2026-11-30"), "order_date >= '2026-11-03'"),
    ({"preset": "all_dates"}, ("2025-12-01", "2026-11-30"), "true"),
])
def test_the_last_weeks_and_all_dates(filters, board, datasets, date, period, where):
    branch = filters.view(board, active(date=date)).cards[1]
    assert (str(branch.period.start), str(branch.period.end)) == period
    [[sales]] = truth(datasets, f"status = 'completed' AND {where}")
    assert sum(row["net_sales"] for row in rows(branch)) == pytest.approx(float(sales))


def test_a_benchmark_of_the_month_before_stays_under_the_slicer(filters, dashboards, analysed, refresher):
    monthly = "SELECT date_trunc('month', order_date)::date AS month, sum(net_sales) AS net_sales FROM restaurant_analytics.orders"
    sql = f"""WITH m AS ({monthly} WHERE status = 'completed' GROUP BY 1)
        SELECT a.month, a.net_sales, b.net_sales AS month_before FROM m a LEFT JOIN m b ON b.month = a.month - INTERVAL '1 month'
        WHERE a.month >= '2026-06-01' AND a.month < '2026-11-01' ORDER BY 1"""
    chart = CHART.model_copy(update={"y": ["net_sales", "month_before"]})
    board = dashboards.create("Benchmark", analysed(sql, chart=chart).id, chart=chart).id
    refresher().refresh(board)
    [card] = dashboards.view(board).cards
    assert months(card)[-1] == "2026-11-01"  # November came with its benchmark
    assert rows(card)[-1]["month_before"] == rows(card)[-2]["net_sales"]

    dates = {"start": "2026-09-15", "end": "2026-10-10"}
    [chosen] = filters.view(board, active(date=dates)).cards
    assert rows(chosen) == rows(card)[-3:-1] and not chosen.filtered.skipped
    assert (str(chosen.period.start), str(chosen.period.end)) == ("2026-09-01", "2026-10-31")  # its rows are whole months
    [khatai] = filters.view(board, active(date=dates, fields=[KHATAI])).cards
    [august] = filters.view(board, active(date={"start": "2026-08-01", "end": "2026-08-31"}, fields=[KHATAI])).cards
    assert rows(khatai)[0]["month_before"] == rows(august)[0]["net_sales"]


def test_the_steps_of_the_slicer_are_saved_and_filter_nothing(filters, dashboards, board):
    dashboards.save_filters(board, Filters(slicer="year"), {})
    view = dashboards.view(board)
    assert view.filters.slicer == "year" and view.cards[0].filtered.start is None
    assert filters.view(board, ActiveFilters(filters=Filters(slicer="day"))).cards == view.cards


def test_a_card_that_should_stay_keeps_its_period(filters, dashboards, analysed):
    past = analysed(question="[test] Sales August to October 2026")
    created = dashboards.create("Past", past.id, chart=CHART, period="fixed")
    [card] = filters.view(created.id, active(date=LAST_WEEK, fields=[DELIVERY])).cards
    assert months(card) == ["2026-08-01", "2026-09-01", "2026-10-01"] and [f.field for f in card.filtered.fields] == ["channel"]
    assert "stay as it is" in card.filtered.skipped[0].why
    [own] = filters.view(created.id, active({card.id: {"date": LAST_WEEK}})).cards
    assert months(own) == ["2026-11-01"] and own.filters.date.preset == "last_7_days"


def test_the_filter_of_a_card_wins_on_it(filters, board):
    cards = filters.view(board, active()).cards
    view = filters.view(board, active({cards[0].id: {"date": {"start": "2026-10-01", "end": "2026-10-31"}, "fields": [
        {"field": "branch", "values": ["Sabail"]}]}}, date=LAST_WEEK, fields=[KHATAI, DELIVERY]))
    month, branch, _ = view.cards
    assert months(month) == ["2026-10-01"]
    assert {f.field: f.values for f in month.filtered.fields} == {"branch": ["Sabail"], "channel": ["delivery"]}
    assert str(branch.period.start) == "2026-11-24" and [row["branch"] for row in rows(branch)] == ["Khatai"]


def test_a_click_filters_the_other_cards(filters, board):
    options = filters.options(board)
    month, branch, source = filters.view(board, active()).cards
    assert {card: target.filter for card, target in options.clicks.items()} == {
        month.id: "date", branch.id: "branch", source.id: "reservation_source"}

    view = filters.view(board, active(click={"card_id": branch.id, "value": "Khatai"}, fields=[{"field": "branch", "values": ["Sabail"]}]))
    assert [c.filtered.fields[0].values for c in view.cards] == [["Khatai"], ["Sabail"], ["Khatai"]]
    view = filters.view(board, active(click={"card_id": month.id, "value": "2026-10-01"}))
    assert view.cards[0].filtered.start is None
    assert [(str(c.period.start), str(c.period.end)) for c in view.cards[1:]] == [("2026-10-01", "2026-10-31")] * 2
    # A value that is no value of the chart changes nothing that could be wrong.
    odd = filters.view(board, active(click={"card_id": month.id, "value": "x"}))
    assert [rows(c) for c in odd.cards] == [rows(c) for c in filters.view(board, active()).cards]


def test_no_data_is_said(filters, dashboards, board, analysed):
    dashboards.add_card(board, analysed().id, metric=NUMBER)
    view = filters.view(board, active(date={"start": "2020-01-01", "end": "2020-01-31"}))
    assert [card.empty for card in view.cards] == [True] * 4
    assert view.cards[0].metric.value is None and rows(view.cards[1]) == []
    week = filters.view(board, active(date=LAST_WEEK)).cards[0]
    assert week.metric.name == NUMBER and week.metric.value > 0 and not week.empty  # one month is left: it is the latest


def test_a_failing_card_stays_and_says_so(filters, board, datasets, monkeypatch):
    before = filters.view(board, active())
    source = datasets.data_source("restaurant")
    run = source.execute_query

    def slow(sql, cancel=None):
        if "reservations" in sql:
            raise RuntimeError("secret detail")
        return run(sql, cancel)

    monkeypatch.setattr(source, "execute_query", slow)
    month, _, failed = filters.view(board, active(fields=[KHATAI])).cards
    assert month.filtered.applied and rows(failed) == rows(before.cards[2])
    assert "internal error" in failed.filtered.skipped[0].why and "secret" not in failed.filtered.skipped[0].why


def test_a_choice_made_again_runs_no_query(filters, board, datasets, monkeypatch):
    filters.view(board, active(fields=[KHATAI]))
    asked = []
    source = datasets.data_source("restaurant")
    run = source.execute_query
    monkeypatch.setattr(source, "execute_query", lambda sql, cancel=None: asked.append(sql) or run(sql, cancel))
    filters.view(board, active())
    filters.view(board, active(fields=[KHATAI]))
    assert asked == []
    filters.forget()
    filters.view(board, active(fields=[KHATAI]))
    assert len(asked) == 4  # the three cards, and the newest day


def test_what_can_be_filtered(filters, board):
    options = filters.options(board)
    fields = {field.name: field for field in options.fields}
    month, branch, source = [card.id for card in filters.view(board, active()).cards]
    assert set(fields["branch"].cards) == {month, branch, source} == set(options.date_cards)
    assert set(fields["channel"].cards) == {month, branch} and fields["reservation_source"].cards == [source]
    assert fields["branch"].values == ["Sabail", "Yasamal", "Khatai"] and fields["branch"].sources == ["Restaurant demo"]
    assert (str(options.first_day), str(options.last_day)) == ("2025-12-01", "2026-11-30")  # the ends of the slicer
    assert "item_name" not in fields and "order_date" not in fields  # no card reads items; a date is no list of values


# -- saved filters ---------------------------------------------------------------------------------------


def test_saved_filters_are_those_of_the_stored_numbers(filters, dashboards, refresher, board, datasets):
    r = refresher(insights({"insight": "Stable."}, {"insight": "Stable."}, {"insight": "Stable."}))
    month, branch, _ = dashboards.view(board).cards
    dashboards.save_filters(board, Filters.model_validate({"fields": [KHATAI]}),
                            {month.id: Filters.model_validate({"date": {"preset": "last_30_days"}})})
    assert dashboards.view(board).refresh_due
    assert r.refresh(board, new_filters=True) == 0
    view = dashboards.view(board)
    assert view.filters.fields[0].values == ("Khatai",) and view.cards[0].filters.date.preset == "last_30_days"
    assert [row["branch"] for row in rows(view.cards[1])] == ["Khatai"] and not view.refresh_due
    assert str(view.cards[0].period.start) == "2026-11-01" and view.cards[1].filters == Filters()
    assert filters.view(board, ActiveFilters(filters=view.filters, cards={month.id: view.cards[0].filters})).cards == view.cards

    r.write_insights(board)  # they are about the filtered numbers, and the model is told so
    assert "Only: Branch = Khatai" in r.llm.calls[0]["user"]
    assert dashboards.view(board).cards[0].insight == "Stable."
    assert filters.view(board, active()).cards[0].insight is None  # without the filter these are other numbers

    dashboards.save_filters(board, Filters(), {})
    r.refresh(board, new_filters=True)
    cleared = dashboards.view(board)
    assert len(rows(cleared.cards[1])) == 3 and not cleared.filters and not cleared.cards[0].filters


def test_an_edit_and_a_saved_filter_do_not_touch_each_other(dashboards, refresher, board):
    branch = dashboards.view(board).cards[1]
    dashboards.save_filters(board, Filters(), {branch.id: Filters.model_validate({"fields": [KHATAI]})})
    refresher().refresh(board, new_filters=True)
    # One bar is left: too few to draw a new chart from, but not a reason to refuse an edit.
    edited = dashboards.edit(board, cards=[CardChange(id=branch.id, chart=BRANCHES.model_copy(update={"title": "Mine"}))])
    card = edited.cards[1]
    assert card.chart.title == "Mine" and card.filters.fields[0].values == ("Khatai",) and len(rows(card)) == 1


def test_a_fixed_card_keeps_its_days_when_a_filter_is_saved_and_removed(dashboards, refresher, analysed):
    created = dashboards.create("Fixed", analysed().id, chart=CHART)
    r = refresher()
    r.refresh(created.id)  # moved to September to November
    [card] = dashboards.edit(created.id, cards=[CardChange(id=created.cards[0].id, period="fixed")]).cards
    for wanted in ({"fields": [KHATAI]}, {}):
        dashboards.save_filters(created.id, Filters.model_validate(wanted), {})
        r.refresh(created.id, new_filters=True)
        [now] = dashboards.view(created.id).cards
        assert months(now) == months(card) and (rows(now) == rows(card)) == (not wanted)


# -- the endpoints -----------------------------------------------------------------------------------------


@pytest.fixture
def client(repository):
    with TestClient(create_app(load_settings(access_mode="public_view"))) as made:
        yield made


def test_the_endpoints(client, dashboards, board):
    options = client.get(f"/dashboards/{board}/filters").json()
    assert {"fields", "date_cards", "clicks", "first_day", "last_day"} == set(options)
    body = {"filters": {"fields": [KHATAI]}}
    looked = client.post(f"/dashboards/{board}/filtered", json=body)  # a visitor may look
    assert looked.status_code == 200 and looked.json()["cards"][0]["filtered"]["fields"][0]["values"] == ["Khatai"]
    assert client.put(f"/dashboards/{board}/filters", json=body).status_code == 401  # but not save
    saved = client.put(f"/dashboards/{board}/filters", json=body, headers=cookie(client))
    assert saved.status_code == 200 and saved.json()["filters"]["fields"] == [KHATAI]
    assert saved.json()["cards"] == client.get(f"/dashboards/{board}").json()["cards"]
    assert client.post(f"/dashboards/{board}/filtered", json={"filters": {"date": {"start": "2026-01-01"}}}).status_code == 422
    assert client.post("/dashboards/00000000-0000-0000-0000-000000000000/filtered", json=body).status_code == 404


# -- several data sources, and the chat ------------------------------------------------------------------------


@pytest.fixture
def file_card(repository, db_settings, dashboards, analysed):
    """A catalog with an uploaded file, and a dashboard with a card of it beside one of the restaurant."""

    catalog = DatasetCatalog.from_settings(db_settings)
    catalog.attach_uploads(repository)
    text = "Date,Branch,E-mail,Amount\n" + "\n".join(
        f"2026-0{month}-10,{branch},{branch.lower()}@example.com,{month * 10 + n}"
        for month in (4, 5, 6) for n, branch in enumerate(("Khatai", "Ganja")))
    prepared = prepare_upload("Costs.csv", text.encode())
    upload_id = f"file_{uuid.uuid4().hex[:12]}"
    repository.create_upload(upload_id, "Costs", "Costs.csv", len(text), prepared.profile, prepared.data)
    created = dashboards.create("Both", analysed(BY_BRANCH, chart=BRANCHES).id, chart=BRANCHES)
    yield catalog, created.id, upload_id
    catalog.close()


def test_one_filter_for_two_data_sources(file_card, repository):
    catalog, board, upload_id = file_card
    service = DashboardService(repository, catalog)
    table = catalog.data_source(upload_id).get_schema().tables[0]
    sql = f"SELECT branch, sum(amount) AS costs FROM {catalog.get(upload_id).schema_name}.{table.name} GROUP BY 1 ORDER BY 1"
    result = catalog.data_source(upload_id).execute_query(sql)
    chart = ChartSpec(query="Costs", type="bar", x="branch", y=["costs"], title="Costs by branch")
    assert profile("q1", to_dataframe(result))[0]
    _, run = repository.create_analysis("[test] Costs", "test-model", upload_id)
    run = repository.finish_run(run.id, RunStatus.COMPLETED)
    repository.add_dashboard_card(board, run, "chart", CardContent(
        chart=chart, query=QueryOutput.from_query_result("Costs", result)).model_dump(mode="json"), max_cards=24)

    looking = DashboardFilters(service, catalog)
    try:
        options = {field.name: field for field in looking.options(board).fields}
        assert options["branch"].sources == ["Restaurant demo", "Costs"] and "Ganja" in options["branch"].values
        assert "e_mail" not in options and "email" not in options  # masked personal data is nothing to choose from
        view = looking.view(board, active(fields=[KHATAI], date={"preset": "last_month"}))
        sales, costs = view.cards
        assert [row["branch"] for row in rows(sales)] == [row["branch"] for row in rows(costs)] == ["Khatai"]
        # Each data source counts from its own newest day: 30 November and 10 June.
        assert (str(sales.period.start), str(costs.period.start)) == ("2026-10-01", "2026-05-01")
        assert rows(costs)[0]["costs"] == 50
    finally:
        looking.close()


def test_the_chat_knows_the_filters(filters, board, repository, dashboards, datasets, db_settings):
    llm = FakeLlm({"DashboardDecision": [DashboardDecision(action="answer", reply="Fine.", sources=["card 1"])] * 2})
    chat = DashboardChat(db_settings, repository, dashboards, datasets, lambda run: None,
                         llm_factory=lambda model, budget: llm, filters=filters)
    chat.ask(board, "How is delivery?", active=active(fields=[DELIVERY], date=LAST_WEEK))
    prompt = llm.calls[0]["user"]
    assert "shows only: the days 2026-11-24 to 2026-11-30; Channel = delivery" in prompt
    assert "Not filtered by channel: Its data does not have this field." in prompt
    chat.ask(board, "And all?")
    assert "Filtered by the user" not in llm.calls[1]["user"]


@pytest.mark.parametrize(("title", "expected"), [
    ("Sales by branch, last three months", True),
    ("Son 3 ayın satışı", True),
    ("Sales of the past week", True),
    ("90-day sales", True),
    ("Top 10 dishes by sales", False),
    ("Top 5 dayparts", False),
    ("Late rate against the same month last year", False),
    ("October 2026 against last year", True),
])
def test_a_title_that_names_days_is_replaced(title, expected):
    assert names_other_days(title) is expected
