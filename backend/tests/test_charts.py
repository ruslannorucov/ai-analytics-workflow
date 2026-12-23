"""Charts: the report's choice checked against the data, our suggestion, and the PDF drawing."""

import pytest
from reportlab.graphics.shapes import Drawing

from app.agents.charts import MAX_CHARTS, charts_for, check_charts, suggest_charts
from app.datasource.base import QueryResult
from app.models.agent_outputs import CHART_ROWS, ChartSpec, QueryOutput
from app.reports.charts import _scale, chart_caption, draw_chart


def _query(purpose, columns, rows, row_count=None):
    return QueryOutput(
        purpose=purpose, sql="SELECT 1", columns=columns, row_count=row_count or len(rows),
        hit_row_limit=False, duration_ms=1, sample_rows=rows,
    )


MONTHLY = _query("Monthly sales", ["month", "orders", "revenue"],
                 [{"month": f"2018-{m:02d}", "orders": 100 + m, "revenue": 1000.5 * m} for m in range(1, 9)])
STATES = _query("Sales by state", ["state_id", "customer_state", "revenue"],
                [{"state_id": i, "customer_state": f"S{i}", "revenue": 50.0 - i} for i in range(20)])
ONE_VALUE = _query("Single month", ["month", "orders"], [{"month": "2018-01", "orders": 5}, {"month": "2018-02", "orders": None}])


def _spec(**update):
    spec = {"query": "monthly SALES", "type": "line", "x": "Month", "y": ["orders"], "title": "Orders by month"}
    return ChartSpec(**(spec | update))


def test_check_charts_matches_names_case_insensitively():
    [chart] = check_charts([_spec()], [MONTHLY])
    assert (chart.query, chart.x, chart.y) == ("Monthly sales", "month", ["orders"])


@pytest.mark.parametrize(
    "spec",
    [
        _spec(query="Unknown query"),
        _spec(x="no_such_column"),
        _spec(y=["month"]),  # not a number
        _spec(y=["no_such_column"]),
    ],
)
def test_check_charts_drops_what_cannot_be_drawn(spec):
    assert check_charts([spec], [MONTHLY]) == []


def test_check_charts_keeps_only_number_columns_and_not_x():
    [chart] = check_charts([_spec(y=["month", "ORDERS", "revenue"])], [MONTHLY])
    assert chart.y == ["orders", "revenue"]


def test_a_benchmark_is_a_dashed_line_beside_another():
    both = ["orders", "revenue"]
    [chart] = check_charts([_spec(y=both, benchmark="Revenue")], [MONTHLY])
    assert chart.benchmark == "revenue"
    lines = [d for d in draw_chart(chart, MONTHLY, width=480).contents if hasattr(d, "lines")][0].lines
    assert [getattr(lines[i], "strokeDashArray", None) for i in (0, 1)] == [None, [5, 3]]
    # Nothing to compare it with, not on the chart, or bars: no benchmark, but still the chart.
    for update in ({"y": ["revenue"]}, {"y": ["orders"]}, {"y": both, "type": "bar"}, {"y": both, "benchmark": "?"}):
        [chart] = check_charts([_spec(**{"benchmark": "revenue"} | update)], [MONTHLY])
        assert chart.benchmark is None


def test_one_value_is_no_chart():
    assert check_charts([_spec(query="Single month")], [ONE_VALUE]) == []
    assert suggest_charts([ONE_VALUE]) == []


def test_suggest_charts_picks_the_form_from_the_data():
    line, hbar = suggest_charts([MONTHLY, STATES])
    assert (line.type, line.x, line.y) == ("line", "month", ["orders"])
    # Many categories read better as horizontal bars; an ID column is not a measure.
    assert (hbar.type, hbar.x, hbar.y) == ("hbar", "customer_state", ["revenue"])


def test_suggestion_charts_the_measure_the_findings_cite():
    [chart] = suggest_charts([MONTHLY], evidence=["q1_revenue_peak"])
    assert chart.y == ["revenue"] and chart.title == "Revenue by Month"


def test_charts_for_prefers_the_reports_choice():
    chosen = _spec(type="bar", y=["revenue"], title="Revenue grew")
    assert charts_for([chosen], [MONTHLY, STATES])[0].title == "Revenue grew"
    assert len(charts_for([_spec(query="nothing")], [MONTHLY, STATES, MONTHLY])) == MAX_CHARTS


def test_query_output_keeps_more_rows_for_charts():
    rows = [(f"2018-01-{d:02d}", d) for d in range(1, 32)]
    result = QueryResult(sql="SELECT 1", columns=["day", "orders"], rows=rows, duration_ms=1, row_limit=1000,
                         hit_row_limit=False)
    output = QueryOutput.from_query_result("Daily orders", result, sample_size=5)
    assert len(output.sample_rows) == 5 and len(output.chart_rows) == 31 and len(output.rows_for_charts) == 31
    small = QueryOutput.from_query_result("Daily orders", result, sample_size=50)
    assert small.chart_rows == [] and len(small.rows_for_charts) == 31
    assert CHART_ROWS >= 365  # a daily series of a year


@pytest.mark.parametrize("kind", ["line", "bar", "hbar"])
def test_draw_chart(kind):
    query = STATES if kind == "hbar" else MONTHLY
    x = "customer_state" if kind == "hbar" else "month"
    spec = _spec(query=query.purpose, type=kind, x=x, y=["revenue"])
    drawing = draw_chart(spec, query, width=480)
    assert isinstance(drawing, Drawing) and drawing.width == 480
    assert drawing.getContents()


def test_chart_caption_says_when_rows_are_left_out():
    spec = _spec(query=STATES.purpose, type="bar", x="customer_state", y=["revenue"])
    assert "first 15 of 20 rows" in chart_caption(spec, STATES)


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [(0, 19.2, (0, 20, 5)), (0, 1234, (0, 1250, 250)), (-3, 7, (-4, 8, 2)), (0, 0, (0, 1, 0.2))],
)
def test_value_axis_uses_round_steps(low, high, expected):
    assert _scale(low, high) == pytest.approx(expected)
