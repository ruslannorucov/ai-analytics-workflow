"""How the dates in stored SQL move with the data. Pure functions: no database."""

import datetime as dt

import pytest

from app.dashboards.period import moved_span, move_sql, names_a_period, plan_move, read_period

NOV_30 = dt.date(2026, 11, 30)
BY_DAY = "SELECT order_date, sum(net_sales) AS sales FROM r.orders WHERE {} GROUP BY 1"
BY_MONTH = "SELECT date_trunc('month', order_date)::date AS month, sum(net_sales) AS sales FROM r.orders WHERE {} GROUP BY 1"
TOTAL = "SELECT branch, sum(net_sales) AS sales FROM r.orders WHERE {} GROUP BY 1"
LAST_3_MONTHS = "order_date >= '2026-09-01' AND order_date < '2026-12-01'"


def day(text):
    return dt.date.fromisoformat(text)


def span(sql, was, now):
    """(first day, last day) of the query when the data grew from `was` to `now`."""
    period = read_period(sql, "postgres")
    assert period.fixed_because is None
    start, end = moved_span(period, plan_move(period, was), now)
    return str(start), str(end)


def reaches(sql, was):
    return plan_move(read_period(sql, "postgres"), was).reaches_data


@pytest.mark.parametrize("where", [
    LAST_3_MONTHS,
    "order_date BETWEEN '2026-09-01' AND '2026-11-30'",
    "order_date BETWEEN DATE '2026-09-01' AND CAST('2026-11-30' AS date)",
    "'2026-09-01' <= order_date AND '2026-12-01' > order_date",
    "order_date >= '2026-09-01'",
    "opened_at >= '2026-09-01 00:00:00' AND opened_at <= '2026-11-30 23:59:59'",
])
def test_the_period_is_read_however_it_is_written(where):
    assert span(BY_DAY.format(where), NOV_30, NOV_30) == ("2026-09-01", "2026-11-30")
    assert reaches(BY_DAY.format(where), NOV_30)


def test_a_chart_by_day_moves_every_day():
    sql = BY_DAY.format(LAST_3_MONTHS)
    assert span(sql, NOV_30, day("2026-12-01")) == ("2026-09-02", "2026-12-01")
    assert span(TOTAL.format(LAST_3_MONTHS), NOV_30, day("2026-12-21")) == ("2026-09-22", "2026-12-21")


def test_a_chart_by_month_moves_when_a_month_is_complete():
    """A December of one day would look like a collapse."""
    sql = BY_MONTH.format(LAST_3_MONTHS)
    assert span(sql, NOV_30, day("2026-12-30")) == ("2026-09-01", "2026-11-30")
    assert span(sql, NOV_30, day("2026-12-31")) == ("2026-10-01", "2026-12-31")
    assert span(sql, NOV_30, day("2027-02-28")) == ("2026-12-01", "2027-02-28")
    written = BY_MONTH.format("order_date BETWEEN '2026-09-01' AND '2026-11-30'")
    assert span(written, NOV_30, day("2027-02-28")) == ("2026-12-01", "2027-02-28")  # the end of a month stays one


def test_a_chart_that_included_the_current_month_still_does():
    was = day("2026-12-10")
    for where in ("order_date >= '2026-10-01' AND order_date <= '2026-12-10'",
                  "order_date >= '2026-10-01' AND order_date < '2026-12-11'", "order_date >= '2026-10-01'"):
        assert span(BY_MONTH.format(where), was, day("2026-12-11")) == ("2026-10-01", "2026-12-11")
        assert span(BY_MONTH.format(where), was, day("2027-01-05")) == ("2026-11-01", "2027-01-05")


def test_the_last_full_months_are_known_in_the_middle_of_a_month():
    was = day("2026-12-10")
    for sql in (BY_MONTH, TOTAL, BY_DAY):
        assert reaches(sql.format(LAST_3_MONTHS), was)
        assert span(sql.format(LAST_3_MONTHS), was, day("2026-12-30")) == ("2026-09-01", "2026-11-30")
        assert span(sql.format(LAST_3_MONTHS), was, day("2026-12-31")) == ("2026-10-01", "2026-12-31")


def test_weeks_start_on_monday():
    sql = "SELECT date_trunc('week', d) AS w, count(*) FROM r.t WHERE d >= '2026-11-02' AND d < '2026-11-30' GROUP BY 1"
    sunday = day("2026-11-29")
    assert span(sql, sunday, day("2026-12-05")) == ("2026-11-02", "2026-11-29")
    assert span(sql, sunday, day("2026-12-06")) == ("2026-11-09", "2026-12-06")


def test_a_past_period_does_not_reach_the_data():
    october = "order_date >= '2026-10-01' AND order_date < '2026-11-01'"
    assert not reaches(BY_DAY.format(october), NOV_30)
    assert not reaches(BY_MONTH.format("order_date BETWEEN '2026-07-01' AND '2026-10-31'"), NOV_30)
    # A person can still let it roll: it keeps its distance to the newest data.
    assert span(BY_DAY.format(october), NOV_30, day("2026-12-05")) == ("2026-10-06", "2026-11-05")


def test_every_date_of_a_comparison_moves_together():
    sql = """SELECT branch,
        sum(net_sales) FILTER (WHERE order_date >= '2026-11-01') AS latest,
        sum(net_sales) FILTER (WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01') AS before
        FROM r.orders WHERE order_date >= '2026-10-01' GROUP BY 1"""
    period = read_period(sql, "postgres")
    assert period.end is None  # open: up to the newest data
    moved = move_sql(sql, "postgres", plan_move(period, NOV_30), day("2026-12-02"))
    for date in ("'2026-11-03'", "'2026-10-03'"):
        assert moved.count(date) == 2
    assert "2026-11-01" not in moved and "2026-10-01" not in moved


def test_only_dates_change_in_the_sql():
    sql = BY_DAY.format("order_date >= '2026-09-01' AND order_date < CAST('2026-12-01' AS date) AND branch = 'Khatai' "
                        "AND opened_at < '2026-12-01 06:30:00' AND net_sales > 2026")
    moved = move_sql(sql, "postgres", plan_move(read_period(sql, "postgres"), NOV_30), day("2026-12-01"))
    assert "'2026-09-02'" in moved and "CAST('2026-12-02' AS DATE)" in moved and "'2026-12-02 06:30:00'" in moved
    assert "'Khatai'" in moved and "> 2026" in moved
    period = read_period(sql, "postgres")
    assert move_sql(sql, "postgres", plan_move(period, NOV_30), NOV_30) == sql  # nothing moves: the same text


def test_months_written_as_text_move_too():
    sql = "SELECT to_char(d, 'YYYY-MM') AS month, count(*) FROM r.t WHERE to_char(d, 'YYYY-MM') IN ('2026-10', '2026-11') GROUP BY 1"
    moved = move_sql(sql, "postgres", plan_move(read_period(sql, "postgres"), NOV_30), day("2026-12-31"))
    assert "'2026-11', '2026-12'" in moved and "'YYYY-MM'" in moved


@pytest.mark.parametrize("sql", [
    "SELECT date_trunc('month', d) AS month, count(*) FROM r.t GROUP BY 1",
    "SELECT count(*) FROM r.t WHERE d > (SELECT max(d) FROM r.t) - INTERVAL '30 days'",
])
def test_sql_without_dates_needs_no_move(sql):
    period = read_period(sql, "postgres")
    assert period.dates == () and period.fixed_because is None


@pytest.mark.parametrize(("sql", "why"), [
    ("SELECT count(*) FROM r.t WHERE EXTRACT(YEAR FROM d) = 2026", "by number"),
    ("SELECT count(*) FROM r.t WHERE date_part('month', d) IN (9, 10)", "by number"),
    ("SELECT count(*) FROM r.t WHERE d >= make_date(2026, 9, 1)", "from numbers"),
    ("SELECT sum(x) FILTER (WHERE d >= '2026-10-01') AS sales_oct FROM r.t", "sales_oct"),
    ("SELECT sum(x) AS q3_sales FROM r.t WHERE d >= '2026-07-01' AND d < '2026-10-01'", "q3_sales"),
    ("SELECT CASE WHEN d < '2026-11-01' THEN 'Oktyabr 2026' ELSE 'x' END AS p FROM r.t", "Oktyabr 2026"),
    ("SELECT count(*) FROM r.t WHERE to_char(d, 'YYYY-MM') = '2026-10' AND d > '2026-01-01' AND date_trunc('day', d) = d", "as text"),
    ("SELECT FROM WHERE", "could not be read"),
])
def test_sql_that_cannot_move_says_why(sql, why):
    assert why in read_period(sql, "postgres").fixed_because


def test_hours_and_weekdays_are_no_period():
    sql = "SELECT EXTRACT(HOUR FROM t) AS hour FROM r.t WHERE EXTRACT(ISODOW FROM d) = 5 AND d >= '2026-09-01'"
    assert read_period(sql, "postgres").fixed_because is None


def test_a_question_can_name_its_period():
    assert names_a_period("Why did sales drop in October 2026?") and names_a_period("Oktyabr satışı")
    assert not names_a_period("Sales per branch in the last three months")
