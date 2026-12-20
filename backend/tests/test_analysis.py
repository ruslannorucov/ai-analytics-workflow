"""Pandas analysis of query results (no database needed)."""

import datetime as dt
from decimal import Decimal

from app.agents import analysis
from app.datasource import QueryResult


def _result(columns, rows):
    return QueryResult(sql="SELECT 1", columns=columns, rows=rows, duration_ms=1, row_limit=1000, hit_row_limit=False)


def _by_name(metrics):
    return {m.name: m.value for m in metrics}


def test_decimals_become_floats():
    frame = analysis.to_dataframe(_result(["month", "rate"], [(dt.date(2018, 1, 1), Decimal("5.25"))]))
    assert frame["rate"].dtype == "float64"


def test_time_series_metrics():
    months = [dt.date(2018, m, 1) for m in range(1, 9)]
    rates = [5, 6, 5, 6, 5, 9, 10, 11]
    frame = analysis.to_dataframe(_result(
        ["purchase_month", "orders", "late_rate_pct"],
        [(m, 1000 + i, Decimal(r)) for i, (m, r) in enumerate(zip(months, rates))],
    ))
    metrics, notes = analysis.profile("q1", frame)
    values = _by_name(metrics)
    assert notes == []
    assert values["q1_periods"] == 8
    assert values["q1_late_rate_pct_latest"] == 11
    assert values["q1_late_rate_pct_previous"] == 10
    assert values["q1_late_rate_pct_change_vs_previous_pct"] == 10.0
    assert values["q1_late_rate_pct_avg_last_3"] == 10.0
    assert values["q1_late_rate_pct_avg_prior_3"] == round((5 + 6 + 5) / 3, 4)
    assert values["q1_late_rate_pct_peak"] == 11
    assert "2018-08-01" in next(m.description for m in metrics if m.name == "q1_late_rate_pct_latest")


def test_time_series_is_sorted_before_comparing():
    frame = analysis.to_dataframe(_result(["month", "orders"], [(dt.date(2018, 2, 1), 20), (dt.date(2018, 1, 1), 10)]))
    values = _by_name(analysis.profile("q2", frame)[0])
    assert values["q2_orders_latest"] == 20 and values["q2_orders_change_vs_previous_pct"] == 100.0


def test_grouped_by_category():
    frame = analysis.to_dataframe(_result(
        ["customer_state", "orders", "late_rate_pct"],
        [("SP", 100, Decimal("4.0")), ("AL", 50, Decimal("20.5")), ("RJ", 80, Decimal("12.0"))],
    ))
    metrics, _ = analysis.profile("q3", frame)
    values = _by_name(metrics)
    assert values["q3_late_rate_pct_max"] == 20.5
    assert "customer_state = AL" in next(m.description for m in metrics if m.name == "q3_late_rate_pct_max")
    assert values["q3_late_rate_pct_min"] == 4.0


def test_single_row_and_id_columns():
    frame = analysis.to_dataframe(_result(["seller_id", "avg_delay_days"], [("abc", Decimal("2.5"))]))
    assert _by_name(analysis.profile("q4", frame)[0]) == {"q4_avg_delay_days": 2.5}


def test_empty_and_non_numeric_results_give_notes():
    assert analysis.profile("q5", analysis.to_dataframe(_result(["a"], [])))[1] == ["q5: the query returned no rows."]
    metrics, notes = analysis.profile("q6", analysis.to_dataframe(_result(["state"], [("SP",), ("RJ",)])))
    assert metrics == [] and "no numeric columns" in notes[0]


def test_change_from_zero_is_not_a_number():
    frame = analysis.to_dataframe(_result(["month", "orders"], [(dt.date(2018, 1, 1), 0), (dt.date(2018, 2, 1), 5)]))
    assert _by_name(analysis.profile("q7", frame)[0])["q7_orders_change_vs_previous_pct"] is None


def _categories():
    rows = [(f"c{i}", Decimal(str(3.5 + i / 10)), Decimal(str(12.0 - i)), reviews)
            for i, reviews in enumerate([200, 150, 400, 120, 300, 250, 180, 330, 90, 210])]
    return analysis.to_dataframe(_result(["category", "avg_review_score", "late_rate_pct", "reviews"], rows))


def _correlations(metrics):
    return {m.name: m for m in metrics if "_corr_" in m.name}


def test_correlation_only_for_the_requested_pair():
    metrics, notes = analysis.profile("q1", _categories(), [("avg_review_score", "late_rate_pct")])
    corr = _correlations(metrics)
    assert list(corr) == ["q1_corr_avg_review_score_vs_late_rate_pct"]  # not reviews, nobody asked
    assert corr["q1_corr_avg_review_score_vs_late_rate_pct"].value < -0.95
    assert corr["q1_corr_avg_review_score_vs_late_rate_pct"].unit == "r"
    description = corr["q1_corr_avg_review_score_vs_late_rate_pct"].description
    assert "strong negative" in description and "10 rows" in description
    assert notes == []


def test_no_correlation_unless_asked():
    assert _correlations(analysis.profile("q1", _categories())[0]) == {}


def test_no_correlation_for_few_rows():
    # A 1-5 review score against its own count of reviews: a real run reported
    # r = -0.6 from these 5 rows as a finding.
    rows = [(1, 3444), (2, 556), (3, 697), (4, 652), (5, 1060)]
    frame = analysis.to_dataframe(_result(["review_score", "reviews_count"], rows))
    metrics, notes = analysis.profile("q1", frame, [("review_score", "reviews_count")])
    assert _correlations(metrics) == {}
    assert "only 5 rows" in notes[-1]


def test_no_correlation_for_unknown_or_constant_columns():
    metrics, notes = analysis.profile("q1", _categories(), [("avg_review_score", "category"), ("x", "reviews")])
    assert _correlations(metrics) == {}
    assert "category is not a numeric column" in notes[0] and "x is not a numeric column" in notes[1]

    frame = analysis.to_dataframe(_result(["category", "x", "y"], [(f"c{i}", i, 5) for i in range(12)]))
    metrics, notes = analysis.profile("q1", frame, [("x", "y")])
    assert _correlations(metrics) == {} and "does not vary" in notes[0]
