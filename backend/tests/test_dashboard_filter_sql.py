"""Filters in stored SQL, without a database: where they go, and which queries they do not fit."""

import datetime as dt

import pytest

from app.dashboards.fields import around, days_of, unit_of
from app.dashboards.filter_sql import (
    CannotFilterError,
    DateColumn,
    View,
    filter_by_dates,
    filter_by_values,
    row_unit,
    trace_output,
)
from app.dashboards.models import CardFilters, DateFilter, FieldFilter, Filters

VIEWS = {
    "orders": View(frozenset("order_id customer_id branch channel status order_date opened_at net_sales".split()),
                   (DateColumn("order_date", {"opened_at": "day"}),)),
    "order_lines": View(frozenset("order_id branch channel item_name line_sales order_date".split()),
                        (DateColumn("order_date"),)),
    "payments": View(frozenset("order_id branch method amount payment_date".split()), (DateColumn("payment_date"),)),
    "reservations": View(frozenset("branch source reservation_date".split()), (DateColumn("reservation_date"),)),
    "menu_items": View(frozenset("item_name category launched_on".split())),
    "deliveries": View(frozenset("bought_at bought_month delivered_at".split()),
                       (DateColumn("bought_at", {"bought_month": "month"}), DateColumn("delivered_at"))),
}
CHANNEL = {"orders": "channel", "order_lines": "channel"}
START, END = dt.date(2026, 11, 10), dt.date(2026, 11, 20)
KEPT = "WHERE channel IN ('delivery')"


def flat(sql):
    return " ".join(sql.split())


def by_channel(sql):
    return flat(filter_by_values(sql, "postgres", VIEWS, CHANNEL, ["delivery"]))


def by_days(sql):
    return flat(filter_by_dates(sql, "postgres", VIEWS, START, END))


def within(column):
    return f"{column} >= CAST('2026-11-10' AS DATE) AND {column} < CAST('2026-11-21' AS DATE)"


# -- values --------------------------------------------------------------------------------------------


def test_a_view_is_restricted_where_it_is_read():
    assert by_channel("SELECT o.branch, sum(o.net_sales) FROM r.orders o GROUP BY 1") == (
        f"SELECT o.branch, SUM(o.net_sales) FROM ( SELECT * FROM r.orders {KEPT} ) AS o GROUP BY 1")


def test_a_name_in_front_of_a_column_still_works():
    sql = by_channel("SELECT r.orders.branch, count(*) FROM r.orders GROUP BY r.orders.branch")
    assert "SELECT orders.branch" in sql and "GROUP BY orders.branch" in sql


def test_values_are_quoted():
    sql = filter_by_values("SELECT count(*) FROM r.orders", "postgres", VIEWS, CHANNEL, ["x') OR 1=1 --"])
    assert "IN ('x'') OR 1=1 --')" in flat(sql)


@pytest.mark.parametrize("sql", [
    "SELECT p.method, sum(p.amount) FROM r.payments p JOIN r.orders o ON o.order_id = p.order_id GROUP BY 1",
    "WITH s AS (SELECT branch, sum(net_sales) n FROM r.orders GROUP BY 1) SELECT branch, n / sum(n) OVER () FROM s",
    "SELECT count(*) FROM r.orders WHERE order_id IN (SELECT order_id FROM r.payments WHERE method = 'card')",
    "SELECT (SELECT count(*) FROM r.orders) AS a, (SELECT count(*) FROM r.order_lines) AS b",
    "WITH d AS (SELECT 1 AS n UNION ALL SELECT 2) SELECT d.n, count(*) FROM d CROSS JOIN r.orders GROUP BY 1",
    "SELECT o.branch, count(m.item_name) FROM r.orders o LEFT JOIN r.menu_items m ON true GROUP BY 1",
])
def test_every_part_is_filtered(sql):
    assert KEPT in by_channel(sql)


@pytest.mark.parametrize("sql", [
    "SELECT source, count(*) FROM r.reservations GROUP BY 1",
    # A ratio of filtered sales and all payments would be wrong without anybody noticing.
    "WITH a AS (SELECT sum(net_sales) s FROM r.orders), b AS (SELECT sum(amount) s FROM r.payments) SELECT a.s / b.s FROM a, b",
    "SELECT 'orders', count(*) FROM r.orders UNION ALL SELECT 'reservations', count(*) FROM r.reservations",
    "SELECT (SELECT count(*) FROM r.orders), (SELECT count(*) FROM r.reservations)",
    "SELECT m.item_name, count(l.order_id) FROM r.menu_items m LEFT JOIN r.order_lines l USING (item_name) GROUP BY 1",
    "SELECT count(*) FROM r.payments WHERE order_id IN (SELECT order_id FROM r.orders)",
])
def test_a_query_that_would_stay_partly_unfiltered_is_refused(sql):
    with pytest.raises(CannotFilterError, match="does not have this field"):
        by_channel(sql)


# -- dates ---------------------------------------------------------------------------------------------


def test_the_period_is_replaced_and_the_rest_stays():
    assert by_days("SELECT order_date, sum(net_sales) FROM r.orders WHERE status = 'completed' "
                   "AND order_date >= '2026-09-01' AND order_date < '2026-12-01' GROUP BY 1") == (
        f"SELECT order_date, SUM(net_sales) FROM r.orders WHERE status = 'completed' AND ( {within('order_date')} ) GROUP BY 1")


@pytest.mark.parametrize("period", [
    "o.order_date BETWEEN '2026-09-01' AND '2026-11-30'", "o.order_date >= DATE '2026-09-01'",
    "('2026-09-01' <= o.order_date)", "o.order_date = '2026-09-01'", "o.order_date IN ('2026-09-01')",
])
def test_every_way_to_write_a_period(period):
    sql = by_days(f"SELECT count(*) FROM r.orders o WHERE {period}")
    assert sql == f"SELECT COUNT(*) FROM r.orders AS o WHERE {within('o.order_date')}"


@pytest.mark.parametrize("sql", [
    "SELECT date_trunc('month', order_date) AS month, count(*) FROM r.orders WHERE date_trunc('month', order_date) >= '2026-09-01' GROUP BY 1",
    "SELECT to_char(order_date, 'YYYY-MM') AS m, count(*) FROM r.orders WHERE to_char(order_date, 'YYYY-MM') = '2026-10' GROUP BY 1",
    "WITH m AS (SELECT date_trunc('month', order_date)::date AS month, sum(net_sales) s FROM r.orders GROUP BY 1) "
    "SELECT month, s FROM m WHERE month >= '2026-09-01'",
])
def test_a_period_in_months_acts_on_the_days(sql):
    """month >= 10 November would lose all of November."""
    filtered = by_days(sql)
    assert f"FROM ( SELECT * FROM r.orders WHERE {within('order_date')} ) AS orders" in filtered
    assert "2026-09" not in filtered and "'2026-10'" not in filtered


def test_a_month_column_of_a_view_uses_its_day_column():
    sql = by_days("SELECT bought_month, count(*) FROM r.deliveries WHERE bought_month >= '2026-08-01' GROUP BY 1")
    assert within("bought_at") in sql and "bought_month >=" not in sql


def test_the_date_the_query_is_about_is_kept():
    assert within("delivered_at") in by_days("SELECT count(*) FROM r.deliveries WHERE delivered_at >= '2026-08-01'")
    assert within("opened_at") in by_days("SELECT count(*) FROM r.orders WHERE opened_at >= '2026-08-01'")


def test_without_a_period_one_of_the_joined_views_gets_it():
    sql = by_days("SELECT p.method, sum(p.amount) FROM r.orders o JOIN r.payments p ON p.order_id = o.order_id GROUP BY 1")
    assert within("order_date") in sql and "payment_date" not in sql


def test_a_part_that_reads_all_days_on_purpose_stays():
    sql = by_days("WITH f AS (SELECT customer_id, min(order_date) AS d FROM r.orders GROUP BY 1) "
                  "SELECT count(*) FROM r.orders o JOIN f USING (customer_id) WHERE o.order_date >= '2026-10-01'")
    assert "MIN(order_date) AS d FROM r.orders GROUP BY 1" in sql and within("o.order_date") in sql


def test_a_day_that_is_left_out_stays_left_out():
    assert "order_date <> '2026-11-15'" in by_days("SELECT count(*) FROM r.orders WHERE order_date <> '2026-11-15'")


@pytest.mark.parametrize("sql, why", [
    ("SELECT CASE WHEN order_date >= '2026-10-01' THEN 'after' ELSE 'before' END, count(*) FROM r.orders GROUP BY 1", "compares"),
    ("SELECT count(*) FILTER (WHERE order_date >= '2026-10-01') FROM r.orders", "compares"),
    ("WITH a AS (SELECT count(*) n FROM r.orders WHERE order_date >= '2026-10-01'), "
     "b AS (SELECT count(*) n FROM r.orders WHERE order_date < '2026-10-01') SELECT a.n, b.n FROM a, b", "compares"),
    ("SELECT count(*) FROM r.orders WHERE order_date < '2026-10-01' OR order_date > '2026-11-01'", "compares"),
    ("SELECT count(*) FROM r.deliveries WHERE bought_at >= '2026-10-01' AND delivered_at < '2026-11-01'", "compares"),
    ("SELECT count(*) FROM r.orders WHERE order_date > (SELECT max(order_date) FROM r.orders) - 30", "back from the newest"),
    ("SELECT count(*) FROM r.orders WHERE order_date >= CURRENT_DATE - INTERVAL '30 days'", "back from the newest"),
    ("SELECT customer_id, min(order_date) FROM r.orders GROUP BY 1", "first or the last"),
    ("SELECT item_name FROM r.menu_items WHERE launched_on >= '2026-01-01'", "launched on"),
    ("SELECT count(*) FROM r.menu_items", "no date"),
    ("SELECT count(*) FROM r.menu_items m WHERE item_name IN "
     "(SELECT item_name FROM r.order_lines WHERE order_date >= '2026-10-01')", "only chooses"),
])
def test_a_query_without_one_period_to_change_is_refused(sql, why):
    with pytest.raises(CannotFilterError, match=why):
        by_days(sql)


# -- what a click means ----------------------------------------------------------------------------------


@pytest.mark.parametrize("sql, name, expected", [
    ("SELECT branch, count(*) n FROM r.orders GROUP BY 1", "branch", ("orders", "branch", "day")),
    ("SELECT branch AS place, count(*) n FROM r.orders GROUP BY 1", "place", ("orders", "branch", "day")),
    ("WITH s AS (SELECT * FROM r.orders) SELECT date_trunc('month', order_date)::date AS m FROM s", "m",
     ("orders", "order_date", "month")),
    ("SELECT branch, count(*) n FROM r.orders GROUP BY 1", "n", None),
    ("SELECT upper(branch) AS b FROM r.orders", "b", None),
    ("SELECT branch FROM r.orders UNION SELECT source FROM r.reservations", "branch", None),
])
def test_the_column_behind_a_result(sql, name, expected):
    origin = trace_output(sql, "postgres", VIEWS, name)
    assert (origin and (origin.view, origin.column, origin.unit)) == expected


@pytest.mark.parametrize("value, unit, days", [
    ("2026-11-10", "day", ("2026-11-10", "2026-11-10")), ("2026-11-09", "week", ("2026-11-09", "2026-11-15")),
    ("2026-02-01", "month", ("2026-02-01", "2026-02-28")), ("2026-12", "month", ("2026-12-01", "2026-12-31")),
    ("2026-10-01T00:00:00", "quarter", ("2026-10-01", "2026-12-31")), ("2026-01-01", "year", ("2026-01-01", "2026-12-31")),
])
def test_the_days_behind_a_point(value, unit, days):
    assert tuple(map(str, unit_of(value, unit))) == days
    assert unit_of("Khatai", unit) is None


@pytest.mark.parametrize("unit, days", [
    ("day", ("2026-11-19", "2026-11-19")), ("week", ("2026-11-16", "2026-11-22")), ("month", ("2026-11-01", "2026-11-30")),
    ("quarter", ("2026-10-01", "2026-12-31")), ("year", ("2026-01-01", "2026-12-31")),
])
def test_the_unit_around_a_day(unit, days):
    assert tuple(map(str, around(dt.date(2026, 11, 19), unit))) == days


# -- each month next to the same month a year before --------------------------------------------------------

BY_MONTH = "m AS (SELECT date_trunc('month', order_date)::date AS month, sum(net_sales) AS n FROM r.orders{} GROUP BY 1)"


@pytest.mark.parametrize("sql", [
    f"WITH {BY_MONTH.format('')} SELECT a.month, a.n, b.n AS before FROM m a LEFT JOIN m b ON b.month = a.month - INTERVAL '1 year' "
    "WHERE a.month >= '2026-06-01' ORDER BY 1 LIMIT 1000",
    f"WITH {BY_MONTH.format('')}, l AS (SELECT month, n, lag(n, 12) OVER (ORDER BY month) AS before FROM m) "
    "SELECT * FROM l WHERE month >= '2026-06-01'",
    "WITH " + BY_MONTH.format(" WHERE order_date >= '2025-06-01' AND order_date < '2026-12-01'")
    + " SELECT a.month, a.n, b.n AS before FROM m a, m b WHERE b.month = a.month - INTERVAL '1 year'",
    "WITH a AS (SELECT date_trunc('month', order_date) AS month, sum(net_sales) AS n FROM r.orders WHERE order_date >= '2026-06-01' "
    "GROUP BY 1), b AS (SELECT date_trunc('month', order_date) + INTERVAL '1 year' AS month, sum(net_sales) AS n FROM r.orders "
    "WHERE order_date >= '2025-06-01' AND order_date < '2025-12-01' GROUP BY 1) "
    "SELECT a.month, a.n, b.n AS before FROM a LEFT JOIN b ON b.month = a.month",
])
def test_the_period_before_stays_in_the_data(sql):
    """The benchmark must not disappear with the days that are not shown."""
    assert row_unit(sql, "postgres", VIEWS) == "month"
    found = by_days(sql)
    inner, chosen = found.split(") AS compared WHERE ")
    assert chosen == f"{within('month')} ORDER BY month ASC"
    assert "2025" not in inner and "2026" not in inner and "LIMIT" not in inner


@pytest.mark.parametrize("sql", [
    f"WITH {BY_MONTH.format('')} SELECT month, n, lag(n) OVER (ORDER BY month) AS b, sum(n) OVER (ORDER BY month) AS total FROM m",
    f"WITH {BY_MONTH.format('')} SELECT month, n - lag(n) OVER (ORDER BY month) AS change FROM m ORDER BY 2 LIMIT 3",
    f"WITH {BY_MONTH.format('')} SELECT to_char(month, 'YYYY-MM') AS month, n, lag(n) OVER (ORDER BY month) AS before FROM m",
    "WITH d AS (SELECT branch, order_date, lag(order_date) OVER (ORDER BY order_date) AS before FROM r.orders) "
    "SELECT branch, count(before) FROM d GROUP BY 1",
])
def test_a_comparison_whose_rows_cannot_be_chosen_stays(sql):
    with pytest.raises(CannotFilterError, match="compares"):
        by_days(sql)


def test_other_date_arithmetic_is_no_comparison():
    late = "SELECT count(*) FROM r.deliveries WHERE delivered_at > bought_at + INTERVAL '3 days'"
    assert row_unit(late, "postgres", VIEWS) is None and within("bought_at") in by_days(late)


# -- the filters themselves --------------------------------------------------------------------------------


# The same cases as in frontend/src/state/slicer.test.js: the slicer shows these days.
@pytest.mark.parametrize("date, days", [
    ({"preset": "last_7_days"}, ("2026-03-04", "2026-03-10")), ({"preset": "last_30_days"}, ("2026-02-09", "2026-03-10")),
    ({"preset": "last_90_days"}, ("2025-12-11", "2026-03-10")), ({"preset": "this_month"}, ("2026-03-01", "2026-03-10")),
    ({"preset": "last_month"}, ("2026-02-01", "2026-02-28")), ({"preset": "this_year"}, ("2026-01-01", "2026-03-10")),
    ({"last": 4, "unit": "day"}, ("2026-03-07", "2026-03-10")), ({"last": 1, "unit": "week"}, ("2026-03-04", "2026-03-10")),
    ({"last": 4, "unit": "month"}, ("2025-11-11", "2026-03-10")), ({"last": 1, "unit": "year"}, ("2025-03-11", "2026-03-10")),
])
def test_relative_periods_count_from_the_newest_day_of_the_data(date, days):
    assert tuple(map(str, days_of(DateFilter(**date), dt.date(2026, 3, 10)))) == days
    assert days_of(DateFilter(**date), None) is None


@pytest.mark.parametrize("count, unit, newest, start", [
    (3, "month", "2026-11-30", "2026-09-01"),  # whole months when the data ends with one
    (1, "month", "2026-03-30", "2026-02-28"), (1, "year", "2028-02-28", "2027-02-28"),
    (999, "year", "2026-11-30", "1027-12-01"),
])
def test_the_last_months_have_the_length_of_months(count, unit, newest, start):
    assert str(days_of(DateFilter(last=count, unit=unit), dt.date.fromisoformat(newest))[0]) == start


def test_what_a_card_sets_itself_wins():
    week, month = DateFilter(preset="last_7_days"), DateFilter(preset="last_30_days")
    khatai, delivery, sabail = (FieldFilter(field=f, values=(v,)) for f, v in (
        ("branch", "Khatai"), ("channel", "delivery"), ("branch", "Sabail")))
    merged = CardFilters.merge(Filters(date=month, fields=(khatai, delivery)), Filters(date=week, fields=(sabail,)))
    assert merged == CardFilters(date=week, own_date=True, fields=(sabail, delivery))
    assert CardFilters.merge(Filters(date=month), Filters()) == CardFilters(date=month)


def test_equal_filters_are_equal():
    a, b = FieldFilter(field="a", values=("x", "y")), FieldFilter(field="b", values=("z",))
    assert Filters(fields=(b, FieldFilter(field="a", values=("y", "x", "x")))) == Filters(fields=(a, b))


@pytest.mark.parametrize("wrong", [
    {"date": {}}, {"date": {"start": "2026-11-02", "end": "2026-11-01"}}, {"date": {"preset": "last_7_days", "end": "2026-11-01"}},
    {"date": {"last": 4}}, {"date": {"unit": "week"}}, {"date": {"last": 0, "unit": "week"}},
    {"date": {"last": 4, "unit": "week", "start": "2026-11-01", "end": "2026-11-02"}}, {"slicer": "week"},
    {"fields": [{"field": "a", "values": []}]}, {"fields": [{"field": "a", "values": ["x"]}, {"field": "a", "values": ["y"]}]},
])
def test_filters_that_make_no_sense_are_refused(wrong):
    with pytest.raises(ValueError):
        Filters.model_validate(wrong)
