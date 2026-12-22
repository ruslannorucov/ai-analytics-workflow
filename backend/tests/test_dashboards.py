"""The daily dashboard: the calculation, when a day is computed, and the numbers against the database."""

import datetime as dt
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import load_settings
from app.dashboards import DashboardService, DayNotAvailableError, UnknownDashboardError
from app.dashboards import service as service_module
from app.dashboards.compute import compute, query_sql, usual_days
from app.datasets import DashboardSpec, DashboardSql, load_templates
from app.datasource import DataSourceConnectionError, QueryExecutionError, QueryRejectedError, QueryResult
from app.history import DashboardSnapshot
from app.main import create_app

TEMPLATE = next(t for t in load_templates() if t.id == "restaurant")
SPEC = TEMPLATE.dashboard
MONDAY = dt.date(2026, 12, 21)
USUAL = usual_days(MONDAY)


# -- the calculation, on small hand-made rows -----------------------------------------------


def daily(sales: dict[str, list], day: dt.date = MONDAY) -> list[dict]:
    """sales: branch -> [the day, 1 week before, 2 weeks before, ...] as (net sales, checks); None: no sales."""
    return [{"day": d, "scope": branch, "net_sales": Decimal(v[0]), "completed_checks": v[1], "dine_in_guests": 2}
            for branch, values in sales.items() for d, v in zip([day, *usual_days(day)], values) if v]


def parts(rows: list[tuple], name: str = "daypart") -> dict[str, list[dict]]:
    """rows: (branch, item, value, usual_total) of one breakdown; the others are empty."""
    keys = ("scope", "item", "value", "usual_total")
    return {b.name: [dict(zip(keys, row)) for row in rows] if b.name == name else [] for b in SPEC.breakdowns}


def scope(numbers, name=None):
    return next(s for s in numbers.scopes if s.name == name)


def kpi(numbers, name, branch=None):
    return next(k for k in scope(numbers, branch).kpis if k.name == name)


def check(numbers, name):
    return next(c for c in numbers.checks if c.name == name)


def test_a_day_is_compared_with_the_average_of_the_same_weekdays():
    assert USUAL == [dt.date(2026, 12, 14), dt.date(2026, 12, 7), dt.date(2026, 11, 30), dt.date(2026, 11, 23)]
    rows = daily({"A": [(90, 3), (100, 2), (120, 4), (80, 2), (100, 2)],
                  "B": [(210, 2), (200, 10), (200, 10), (200, 10), (200, 10)]})
    numbers = compute(SPEC, MONDAY, rows, parts([]), [])
    assert numbers.weekday == "Monday" and [s.label for s in numbers.scopes] == ["All branches", "A", "B"]
    sales = kpi(numbers, "net_sales")
    assert (sales.value, sales.usual, sales.change_pct) == (300, 300, 0)
    assert (kpi(numbers, "net_sales", "A").usual, kpi(numbers, "net_sales", "A").change_pct) == (100, -10)
    # The average check is total sales / total checks, not the average of the branches' averages
    # (30 and 105 on the day, 40 and 20 usually).
    average = kpi(numbers, "avg_check")
    assert (average.value, average.usual, average.change_pct) == (60, 24, 150)


def test_a_missing_branch_is_named_and_does_not_look_like_a_drop():
    usual = [(100, 2)] * 4
    numbers = compute(SPEC, MONDAY, daily({"A": [(100, 2), *usual], "B": [None, *usual]}), parts([]), [])
    sales = kpi(numbers, "net_sales")
    assert (sales.value, sales.usual, sales.change_pct) == (100, 100, 0)  # not 100 against 200
    assert numbers.missing == ["B"] and numbers.complete is False
    assert check(numbers, "scopes_reported").status == "warning"
    assert "No sales from B; 1 of 2 reported" in check(numbers, "scopes_reported").detail
    missing = scope(numbers, "B")
    assert missing.has_data is False and [k.value for k in missing.kpis] == [None] * 4
    assert missing.trend[-1].value is None and missing.trend[-8].value == 100  # a gap, not a zero


def test_a_usual_day_without_sales_is_left_out_of_the_average():
    numbers = compute(SPEC, MONDAY, daily({"A": [(90, 3), (100, 2), None, (80, 2), (120, 2)]}), parts(
        [("A", "lunch", Decimal(90), Decimal(300))]), [])
    assert kpi(numbers, "net_sales").usual == 100 and scope(numbers).usual_days == 3
    assert "A has 3" in check(numbers, "usual_days").detail
    assert scope(numbers).breakdowns[1].items[0].usual == 100  # 300 over the 3 days with sales


def test_a_new_branch_counts_in_the_total_but_not_in_the_change():
    rows = daily({"Old": [(110, 2)] + [(100, 2)] * 4, "New": [(50, 1), (40, 1)]})
    numbers = compute(SPEC, MONDAY, rows, parts([("Old", "lunch", 110, 400), ("New", "lunch", 50, 40)]), [])
    sales = kpi(numbers, "net_sales")
    assert (sales.value, sales.usual, sales.change_pct) == (160, 100, 10)
    assert numbers.not_compared == ["New"] and numbers.missing == []
    assert kpi(numbers, "net_sales", "New").usual is None and kpi(numbers, "net_sales", "New").change_pct is None
    lunch = scope(numbers).breakdowns[1].items[0]
    assert (lunch.value, lunch.usual, lunch.change_pct) == (160, 100, 10)


def test_a_day_without_any_sales():
    numbers = compute(SPEC, MONDAY, daily({"A": [None] + [(100, 2)] * 4}), parts([]), [])
    assert numbers.complete is False and check(numbers, "day_has_sales").status == "fail"
    assert "No sales were recorded on Monday, 21 December 2026." == check(numbers, "day_has_sales").detail
    assert scope(numbers).has_data is False and kpi(numbers, "net_sales").value is None


def test_breakdown_order_top_and_total():
    rows = daily({"A": [(60, 3)] + [(40, 2)] * 4})
    everything = {
        "hour": [{"scope": "A", "item": h, "value": v, "usual_total": 80} for h, v in ((9, 20), (10, 0), (21, 40))],
        "daypart": [{"scope": "A", "item": i, "value": v, "usual_total": 80} for i, v in (("dinner", 40), ("lunch", 15))],
        "dish": [{"scope": "A", "item": f"Dish {n}", "value": n, "usual_total": 0} for n in range(9)],
    }
    numbers = compute(SPEC, MONDAY, rows, everything, [])
    hour, daypart, dish = scope(numbers).breakdowns
    assert [i.item for i in hour.items] == ["9", "10", "21"]  # as numbers, and an hour without sales stays
    assert [i.item for i in daypart.items] == ["lunch", "dinner"]  # the order of the template
    assert [i.item for i in dish.items] == [f"Dish {n}" for n in (8, 7, 6, 5, 4, 3)]
    assert dish.items[0].usual == 0 and dish.items[0].change_pct is None  # no percentage of nothing
    # The dayparts add up to 55, the day has 60.
    problem = check(numbers, "parts_add_up")
    assert problem.status == "fail" and "Sales by part of the day is off by 5.00" in problem.detail
    assert "Sales by hour" not in problem.detail and numbers.complete is False


# -- the approved SQL in the template ----------------------------------------------------------


def test_only_dates_go_into_the_sql():
    sql = query_sql("SELECT {day} WHERE d IN ({usual_days}) AND d >= {first_day}", MONDAY)
    assert sql == ("SELECT DATE '2026-12-21' WHERE d IN (DATE '2026-12-14', DATE '2026-12-07', DATE '2026-11-30', "
                   "DATE '2026-11-23') AND d >= DATE '2026-11-23'")


def test_wrong_dashboard_templates_are_refused():
    with pytest.raises(ValidationError, match="unknown placeholders: branch"):
        DashboardSql(purpose="Sales", sql="SELECT 1 WHERE d = {day} AND b = {branch}")
    with pytest.raises(ValidationError, match="must use {day}"):
        DashboardSql(purpose="Sales", sql="SELECT 1 AS value")
    values = SPEC.model_dump()
    with pytest.raises(ValidationError, match="unknown timezone"):
        DashboardSpec.model_validate({**values, "timezone": "Asia/Nowhere"})
    with pytest.raises(ValidationError, match="is not one of the kpis"):
        DashboardSpec.model_validate({**values, "trend": "profit"})
    with pytest.raises(ValidationError, match="needs .coverage."):
        type(TEMPLATE).model_validate({**TEMPLATE.model_dump(by_alias=True), "coverage": None})


# -- when a day is computed ----------------------------------------------------------------------


class FakeSource:
    """Answers the dashboard queries for one branch and counts them."""

    def __init__(self):
        self.latest, self.sales, self.queries = MONDAY, Decimal(100), 0
        self.error, self.cut = None, False

    def execute_query(self, sql):
        if self.error:
            raise self.error
        if "first_day" in sql:
            rows, columns = [(dt.date(2025, 12, 1), self.latest)], ["first_day", "last_day"]
        else:
            self.queries += 1
            days = [d for d in (MONDAY, *USUAL) if d <= self.latest]
            columns = ["day", "scope", "net_sales", "completed_checks", "dine_in_guests"]
            rows = [(d, "A", self.sales, 2, 2) for d in days]
            if "usual_total" in sql:
                columns, rows = ["scope", "item", "value", "usual_total"], [("A", "lunch", self.sales, 4 * self.sales)]
        return QueryResult(sql=sql, columns=columns, rows=rows, duration_ms=1, row_limit=1000, hit_row_limit=self.cut)


class FakeRepository:
    def __init__(self):
        self.saved = {}

    def get_dashboard_snapshot(self, dashboard, day):
        return self.saved.get((dashboard, day))

    def latest_dashboard_snapshots(self):
        return {key[0]: self.saved[key] for key in sorted(self.saved)}

    def save_dashboard_snapshot(self, dashboard, day, dataset, version, content, complete):
        now = dt.datetime.now(dt.UTC)
        snapshot = DashboardSnapshot(dashboard=dashboard, day=day, dataset=dataset, version=version, content=content,
                                     complete=complete, created_at=now, updated_at=now)
        self.saved[(dashboard, day)] = snapshot
        return snapshot


class FakeCatalog:
    def __init__(self, source, spec=SPEC):
        self.source, self.templates = source, [TEMPLATE.model_copy(update={"dashboard": spec})]

    def data_source(self, dataset_id):
        return self.source


ALL_QUERIES = 1 + len(SPEC.breakdowns)


@pytest.fixture
def source():
    return FakeSource()


@pytest.fixture
def saved():
    return FakeRepository()


@pytest.fixture
def service(source, saved):
    return DashboardService(FakeCatalog(source), saved, today=lambda zone: MONDAY + dt.timedelta(days=1))


def test_a_day_is_computed_once(service, source):
    first = service.view(SPEC.id)
    assert (first.numbers.day, first.latest_day, first.expected_day, first.notice) == (MONDAY, MONDAY, MONDAY, None)
    assert [q.name for q in first.numbers.queries] == ["daily", "hour", "daypart", "dish"]
    assert source.queries == ALL_QUERIES
    assert service.view(SPEC.id, MONDAY) == first and source.queries == ALL_QUERIES  # from the snapshot
    [summary] = service.summaries()
    assert (summary.title, summary.latest_day) == ("Restaurant overview", MONDAY)


def test_refresh_computes_again(service, source):
    service.view(SPEC.id)
    source.sales = Decimal(120)
    assert kpi(service.view(SPEC.id).numbers, "net_sales").value == 100
    assert kpi(service.view(SPEC.id, refresh=True).numbers, "net_sales").value == 120
    assert source.queries == 2 * ALL_QUERIES


def test_changed_queries_are_computed_again(service, source, saved):
    service.view(SPEC.id)
    changed = DashboardService(FakeCatalog(source, SPEC.model_copy(update={"title": "Overview"})), saved,
                               today=lambda zone: MONDAY + dt.timedelta(days=1))
    changed.view(SPEC.id)
    assert source.queries == 2 * ALL_QUERIES


def test_an_incomplete_day_is_tried_again_after_a_while(service, source, saved):
    service.view(SPEC.id)
    [(key, snapshot)] = saved.saved.items()
    saved.saved[key] = snapshot.model_copy(update={"complete": False})
    service.view(SPEC.id)
    assert source.queries == ALL_QUERIES  # just computed: not at every visit
    old = snapshot.updated_at - dt.timedelta(seconds=service_module.RETRY_SECONDS)
    saved.saved[key] = snapshot.model_copy(update={"complete": False, "updated_at": old})
    service.view(SPEC.id)
    assert source.queries == 2 * ALL_QUERIES


def test_late_data_shows_the_latest_day_and_says_so(service, source):
    source.latest = USUAL[0]
    view = service.view(SPEC.id)
    assert (view.numbers.day, view.expected_day) == (USUAL[0], MONDAY)
    assert view.notice == ("Yesterday's data has not arrived yet. The latest day is Monday, 14 December 2026.")
    with pytest.raises(DayNotAvailableError, match="no data for 2026-12-21"):
        service.view(SPEC.id, MONDAY)
    with pytest.raises(DayNotAvailableError, match="2025-12-01 to 2026-12-14"):
        service.view(SPEC.id, dt.date(2025, 11, 30))


def test_yesterday_depends_on_the_timezone_of_the_business(source, saved):
    zones = []
    DashboardService(FakeCatalog(source), saved,
                     today=lambda zone: zones.append(zone.key) or MONDAY + dt.timedelta(days=1)).view(SPEC.id)
    assert zones == ["Asia/Baku"]


def test_the_saved_numbers_are_shown_when_the_database_is_down(service, source, saved):
    source.error = DataSourceConnectionError("down")
    with pytest.raises(DataSourceConnectionError):
        service.view(SPEC.id)  # nothing saved yet
    source.error = None
    service.view(SPEC.id)
    source.error = DataSourceConnectionError("down")
    restarted = DashboardService(FakeCatalog(source), saved, today=lambda zone: MONDAY + dt.timedelta(days=1))
    view = restarted.view(SPEC.id)
    assert view.numbers.day == MONDAY and "cannot be reached" in view.notice
    with pytest.raises(DataSourceConnectionError):
        restarted.view(SPEC.id, refresh=True)
    source.error = QueryRejectedError("table_not_allowed", "no")  # a broken template is not hidden
    with pytest.raises(QueryRejectedError):
        restarted.view(SPEC.id)


def test_a_cut_result_gives_no_numbers(service, source, saved):
    source.cut = True
    with pytest.raises(QueryExecutionError, match="more than 1000 rows"):
        service.view(SPEC.id)
    assert saved.saved == {}


def test_unknown_dashboard(service):
    with pytest.raises(UnknownDashboardError):
        service.view("weather")


# -- against the database ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client(db_settings, repository, datasets):
    datasets.data_source("restaurant").get_schema()
    settings = load_settings(demo_access_code="open-sesame")
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_the_numbers_match_independent_sql(client, datasets):
    """The same numbers from another view, added up in another way."""
    source = datasets.data_source("restaurant")
    view = client.get("/dashboards/restaurant_overview").json()
    numbers = view["numbers"]
    day, usual = numbers["day"], numbers["usual_days"]
    assert day == view["latest_day"]
    rows = source.execute_query(
        "SELECT sales_date, branch, net_sales, orders, dine_in_guests FROM restaurant_analytics.daily_branch_sales "
        f"WHERE sales_date >= DATE '{day}' - 35").to_records()
    branches = sorted({r["branch"] for r in rows})
    assert [s["name"] for s in numbers["scopes"]] == [None, *branches]

    def amounts(branch, days, column):
        return [float(r[column]) for r in rows if r["branch"] == branch and r["sales_date"].isoformat() in days]

    columns = {"net_sales": "net_sales", "completed_checks": "orders", "dine_in_guests": "dine_in_guests"}
    reported = [b for b in branches if amounts(b, [day], "orders")]
    for shown in numbers["scopes"]:
        scopes = [shown["name"]] if shown["name"] else reported
        kpis = {k["name"]: k for k in shown["kpis"]}
        for name, column in columns.items():
            value = sum(sum(amounts(b, [day], column)) for b in scopes)
            normal = sum(sum(a := amounts(b, usual, column)) / len(a) for b in scopes)
            assert kpis[name]["value"] == pytest.approx(value, abs=0.01), (shown["label"], name)
            assert kpis[name]["usual"] == pytest.approx(normal, abs=0.01), (shown["label"], name)
            assert kpis[name]["change_pct"] == pytest.approx((value / normal - 1) * 100, abs=0.06)
        assert kpis["avg_check"]["value"] == pytest.approx(
            kpis["net_sales"]["value"] / kpis["completed_checks"]["value"], abs=0.01)
        trend = {p["day"]: p["value"] for p in shown["trend"]}
        assert len(trend) == 28 and trend[day] == kpis["net_sales"]["value"]
        hours = next(b for b in shown["breakdowns"] if b["name"] == "hour")["items"]
        assert sum(i["value"] for i in hours) == pytest.approx(kpis["net_sales"]["value"], abs=0.1)
        assert sum(i["usual"] for i in hours) == pytest.approx(kpis["net_sales"]["usual"], abs=0.2)

    top = source.execute_query(
        "SELECT item_name, sum(quantity * unit_price) AS sales FROM restaurant_analytics.order_lines "
        f"WHERE order_status = 'completed' AND voided = false AND order_date = DATE '{day}' "
        "GROUP BY item_name ORDER BY sales DESC, item_name LIMIT 6").rows
    dishes = next(b for b in numbers["scopes"][0]["breakdowns"] if b["name"] == "dish")["items"]
    assert [(d["item"], d["value"]) for d in dishes] == [(name, float(sales)) for name, sales in top]


def test_a_closed_branch_in_the_demo_data(client, datasets):
    """The demo has days when a branch recorded nothing: the dashboard names it and compares the others."""
    rows = datasets.data_source("restaurant").execute_query(
        "SELECT sales_date, string_agg(branch, ',') AS branches FROM restaurant_analytics.daily_branch_sales "
        "GROUP BY sales_date HAVING count(*) = 2 AND sales_date > DATE '2026-01-15' ORDER BY sales_date LIMIT 1").rows
    day, branches = rows[0]
    numbers = client.get("/dashboards/restaurant_overview", params={"day": day.isoformat()}).json()["numbers"]
    [missing] = numbers["missing"]
    assert missing not in branches.split(",") and numbers["complete"] is False
    everything = numbers["scopes"][0]["kpis"][0]
    others = [s["kpis"][0] for s in numbers["scopes"][1:] if s["name"] != missing]
    assert everything["usual"] == pytest.approx(sum(k["usual"] for k in others), abs=0.02)


def test_dashboard_api(client):
    view = client.get("/dashboards/restaurant_overview").json()
    assert (view["title"], view["dataset"], view["scope_label"]) == ("Restaurant overview", "restaurant", "Branch")
    assert all("restaurant_analytics." in q["sql"] for q in view["numbers"]["queries"])
    [listed] = client.get("/dashboards").json()["items"]
    assert (listed["id"], listed["latest_day"]) == ("restaurant_overview", view["latest_day"])

    assert client.get("/dashboards/weather").status_code == 404
    assert client.get("/dashboards/restaurant_overview", params={"day": "2020-01-01"}).status_code == 404
    assert client.get("/dashboards/restaurant_overview", params={"day": "yesterday"}).status_code == 422

    refresh = "/dashboards/restaurant_overview/refresh"
    assert client.post(refresh).status_code == 401
    again = client.post(refresh, headers={"X-Access-Code": "open-sesame"}).json()
    assert again["updated_at"] > view["updated_at"]
    assert again["numbers"]["scopes"] == view["numbers"]["scopes"]
