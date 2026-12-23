"""Chart colours: modes, checks, and the same colours in the PDF, PowerPoint and Excel."""

import io
from dataclasses import replace

import pytest
from openpyxl import load_workbook
from pptx import Presentation
from pptx.enum.dml import MSO_LINE

from app.agents.chart_colors import MUTED, RAMPS, ZERO, check_colors, hue, point_colors, series_colors
from app.agents.charts import check_charts, resolve_chart
from app.models.agent_outputs import ChartColors, ChartSpec, QueryOutput
from app.reports import build_report_content, export_report
from test_reports import _run, _steps

ROWS = [{"month": "2018-01-01", "sales": 10}, {"month": "2018-02-01", "sales": 40},
        {"month": "2018-03-01", "sales": 25}, {"month": "2018-04-01", "sales": -5},
        {"month": "2018-05-01", "sales": None}]
QUERY = QueryOutput(purpose="Monthly sales", sql="SELECT 1", columns=["month", "sales"], row_count=5,
                    hit_row_limit=False, duration_ms=1, sample_rows=ROWS)


def bar(**colors):
    return ChartSpec(query="Monthly sales", type="bar", x="month", y=["sales"], title="Sales",
                     colors=ChartColors(**colors) if colors else None)


def test_gradient_by_value_is_one_hue_light_to_dark():
    ramp = RAMPS["blue"]
    assert point_colors(bar(mode="by_value", hues=["blue"]), ROWS) == [ramp[2], ramp[6], ramp[4], ramp[0], MUTED]
    low_dark = point_colors(bar(mode="by_value", hues=["blue"], order="low_dark"), ROWS)
    assert low_dark[1] == ramp[0] and low_dark[3] == ramp[6]
    assert point_colors(bar(mode="by_value"), ROWS)[1] == RAMPS["green"][6]  # default hue


def test_highlight_named_periods_or_the_top_and_bottom():
    named = point_colors(bar(mode="highlight", hues=["orange"], highlight=["2018-03"]), ROWS)
    assert named == [MUTED, MUTED, hue("orange"), MUTED, MUTED]  # "2018-03" matches 2018-03-01
    top = point_colors(bar(mode="highlight", top=2), ROWS)
    assert top == [MUTED, hue("green"), hue("green"), MUTED, MUTED]
    assert point_colors(bar(mode="highlight", bottom=1), ROWS)[3] == hue("green")


def test_diverging_colours_positive_and_negative():
    colors = point_colors(bar(mode="diverging"), ROWS + [{"month": "2018-06-01", "sales": 0}])
    assert colors == [hue("blue"), hue("blue"), hue("blue"), hue("red"), MUTED, ZERO]


def test_series_hues_and_the_default_palette():
    spec = bar(mode="series", hues=["purple"])
    assert series_colors(spec, ["#000000"]) == [hue("purple")] and point_colors(spec, ROWS) is None
    assert series_colors(bar(), ["#000000"]) == ["#000000"]


@pytest.mark.parametrize(("spec", "reason"), [
    (bar(mode="by_value").model_copy(update={"type": "line"}), "need a bar chart with one value column"),
    (bar(mode="highlight"), "needs the categories to colour"),
    (bar(mode="highlight", highlight=["2019-01"]), '2019-01 is not a value of "month"'),
    (bar(mode="series", hues=["red", "blue"]), "1 value column(s) but 2 colours"),
])
def test_colours_that_do_not_fit_are_explained(spec, reason):
    assert reason in check_colors(spec, ROWS)
    assert reason in resolve_chart(spec, [QUERY])


def test_the_insight_agent_keeps_its_chart_without_the_wrong_colours():
    [chart] = check_charts([bar(mode="highlight", highlight=["nope"])], [QUERY])
    assert chart.colors is None


def test_ramps_read_on_both_chart_surfaces():
    def luminance(color):
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    def contrast(a, b):
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    for steps in RAMPS.values():
        assert len(steps) == 7
        assert all(contrast(c, "#ffffff") >= 2 and contrast(c, "#161b19") >= 2 for c in steps)
        assert contrast(steps[3], "#ffffff") >= 4 and contrast(steps[3], "#161b19") >= 4


def test_exports_draw_the_same_bar_colours():
    spec = ChartSpec(query="Monthly late delivery rate", type="bar", x="month", y=["late_pct"], title="Peak",
                     colors=ChartColors(mode="highlight", hues=["red"], highlight=["2018-03"]))
    content = replace(build_report_content(_run(), _steps(), "Olist"), charts=[spec])
    assert export_report(content, "pdf")[0].startswith(b"%PDF-")

    deck = Presentation(io.BytesIO(export_report(content, "pptx")[0]))
    [chart] = [s.chart for slide in deck.slides for s in slide.shapes if s.has_chart]
    points = chart.plots[0].series[0].points
    assert str(points[0].format.fill.fore_color.rgb) == hue("red")[1:].upper()
    assert str(points[1].format.fill.fore_color.rgb) == MUTED[1:].upper()

    book = load_workbook(io.BytesIO(export_report(content, "xlsx")[0]))
    [excel_chart] = book["Q1 Monthly late delivery rate"]._charts
    fills = [getattr(p.graphicalProperties.solidFill.srgbClr, "val", p.graphicalProperties.solidFill.srgbClr)
             for p in excel_chart.series[0].dPt]
    assert fills == [hue("red")[1:].upper(), MUTED[1:].upper(), MUTED[1:].upper()]


def test_exports_draw_the_benchmark_dashed():
    query = QueryOutput(purpose="Rate by month", sql="", columns=["month", "rate", "rate_year_before"], row_count=2,
                        hit_row_limit=False, duration_ms=1,
                        sample_rows=[{"month": "2026-01-01", "rate": 4.1, "rate_year_before": 3.9},
                                     {"month": "2026-02-01", "rate": 4.3, "rate_year_before": None}])
    spec = ChartSpec(query=query.purpose, type="line", x="month", y=["rate", "rate_year_before"], title="Rate",
                     benchmark="rate_year_before")
    content = build_report_content(_run(), _steps(), "Olist")
    content = replace(content, charts=[spec], analysis=content.analysis.model_copy(update={"queries": [query]}))
    assert export_report(content, "pdf")[0].startswith(b"%PDF-")

    deck = Presentation(io.BytesIO(export_report(content, "pptx")[0]))
    [chart] = [s.chart for slide in deck.slides for s in slide.shapes if s.has_chart]
    assert [s.format.line.dash_style for s in chart.plots[0].series] == [None, MSO_LINE.DASH]

    book = load_workbook(io.BytesIO(export_report(content, "xlsx")[0]))
    [excel_chart] = next(ws._charts for ws in book if ws._charts)
    assert [s.graphicalProperties.line.dashStyle for s in excel_chart.series] == ["solid", "dash"]
