"""Charts in the PDF report, drawn with ReportLab's own graphics (vector, no extra package).

The chart specs come from the run (app/agents/charts.py): the Insight Agent's
choice checked against the data, or our code's suggestion. Every value drawn here
is a value of the query's stored rows (QueryOutput.rows_for_charts).

Colours: the interface's green first, then orange and blue. The three were
checked for colour-blind separation (dataviz palette validator); the legend and
the axis labels carry identity too, so colour is never the only cue.
"""

import math
import re

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.shapes import Drawing, String
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.lib import colors

from app.agents.chart_colors import point_colors, series_colors
from app.models.agent_outputs import ChartSpec, JsonScalar, QueryOutput

PALETTE = ["#0f7a50", "#f47230", "#257de0"]  # the default series colours, as in the interface
SERIES = [colors.HexColor(c) for c in PALETTE]
AXIS = colors.HexColor("#56615b")
GRID = colors.HexColor("#e1e6e3")
FONT = "Sans"

BAR_ROWS = 15  # bars beyond this are left out (the caption says so)
HEIGHT = 190
MARKER_ROWS = 40
HBAR_ROW = 15  # height of one horizontal bar row
_ISO_DAY = re.compile(r"^(\d{4}-\d{2}-\d{2})([T ].*)?$")


def chart_rows(spec: ChartSpec, query: QueryOutput) -> tuple[list[dict[str, JsonScalar]], int]:
    """The rows the chart shows and how many rows the result has in all."""
    rows = query.rows_for_charts
    total = max(query.row_count, len(rows))
    return (rows if spec.type == "line" else rows[:BAR_ROWS]), total


def draw_chart(spec: ChartSpec, query: QueryOutput, width: float) -> Drawing:
    rows, _ = chart_rows(spec, query)
    labels = _labels([row.get(spec.x) for row in rows])
    series = [[_number(row.get(column)) for row in rows] for column in spec.y]
    legend_height = 16 if len(spec.y) > 1 else 0
    palette = [colors.HexColor(c) for c in series_colors(spec, PALETTE)]
    bar_colors = point_colors(spec, rows)  # one colour per bar (by value, highlight, diverging)

    if spec.type == "hbar":
        height = max(HEIGHT, HBAR_ROW * len(rows) + 40) + legend_height
        drawing = Drawing(width, height)
        chart = HorizontalBarChart()
        label_width = min(150, 6 + 4.6 * max((len(t) for t in labels), default=4))
        chart.x, chart.y = label_width + 6, 22 + legend_height
        chart.width, chart.height = width - chart.x - 10, height - chart.y - 8
        chart.data = [[v if v is not None else 0 for v in s][::-1] for s in series]  # first row on top
        chart.categoryAxis.categoryNames = labels[::-1]
        chart.categoryAxis.labels.boxAnchor = "e"
        chart.categoryAxis.labels.dx = -4
        chart.categoryAxis.tickLeft = 0
        value_axis = chart.valueAxis
        chart.barSpacing, chart.groupSpacing = 1, 5
    else:
        height = HEIGHT + legend_height
        drawing = Drawing(width, height)
        chart = HorizontalLineChart() if spec.type == "line" else VerticalBarChart()
        angled = spec.type == "bar" and (len(labels) > 6 or max((len(t) for t in labels), default=0) > 10)
        chart.x, chart.y = 46, (40 if angled else 22) + legend_height
        chart.width, chart.height = width - chart.x - 10, height - chart.y - 8
        chart.categoryAxis.categoryNames = _thin(labels, max_labels=12 if spec.type == "line" else len(labels))
        chart.categoryAxis.labels.boxAnchor = "n"
        chart.categoryAxis.labels.dy = -5
        chart.categoryAxis.tickDown = 3
        if angled:
            chart.categoryAxis.labels.angle = 30
            chart.categoryAxis.labels.boxAnchor = "ne"
        value_axis = chart.valueAxis
        if spec.type == "line":
            chart.data = series
            chart.joinedLines = 1
            for i in range(len(series)):
                chart.lines[i].strokeWidth = 2
                chart.lines[i].strokeColor = palette[i]
                if spec.y[i] == spec.benchmark:
                    chart.lines[i].strokeDashArray = [5, 3]
                elif len(rows) <= MARKER_ROWS:  # few points: dots show where the values are
                    chart.lines[i].symbol = makeMarker("FilledCircle", size=4.5, fillColor=palette[i],
                                                       strokeColor=colors.white, strokeWidth=0.8)
        else:
            chart.data = [[v if v is not None else 0 for v in s] for s in series]
            chart.barSpacing, chart.groupSpacing = 1, 6

    if spec.type != "line":
        for i in range(len(series)):
            chart.bars[i].fillColor = palette[i]
            chart.bars[i].strokeColor = None
        for i, color in enumerate(bar_colors or []):
            index = len(rows) - 1 - i if spec.type == "hbar" else i  # hbar draws the first row on top
            chart.bars[(0, index)].fillColor = colors.HexColor(color)

    values = [v for s in series for v in s if v is not None]
    low, high = min(values, default=0), max(values, default=1)
    value_axis.valueMin, value_axis.valueMax, value_axis.valueStep = _scale(min(0, low), max(0, high))
    value_axis.labelTextFormat = _short_number
    value_axis.visibleGrid = 1
    value_axis.gridStrokeColor = GRID
    value_axis.gridStrokeWidth = 0.5
    value_axis.strokeColor = GRID
    for axis in (chart.categoryAxis, value_axis):
        axis.labels.fontName = FONT
        axis.labels.fontSize = 7
        axis.labels.fillColor = AXIS
    chart.categoryAxis.strokeColor = AXIS
    chart.categoryAxis.strokeWidth = 0.6
    drawing.add(chart)

    if len(spec.y) > 1:
        legend = Legend()
        legend.x, legend.y = chart.x, 6
        legend.alignment = "right"
        legend.columnMaximum = 1
        legend.deltax = 110
        legend.fontName, legend.fontSize, legend.fillColor = FONT, 7.5, AXIS
        legend.boxAnchor = "sw"
        legend.dx = legend.dy = 7
        legend.colorNamePairs = [(palette[i], _humanize(column)) for i, column in enumerate(spec.y)]
        drawing.add(legend)
    if not values:
        drawing.add(String(width / 2, height / 2, "No values to draw", fontName=FONT, fontSize=8,
                           fillColor=AXIS, textAnchor="middle"))
    return drawing


def chart_caption(spec: ChartSpec, query: QueryOutput) -> str:
    rows, total = chart_rows(spec, query)
    shown = f"first {len(rows)} of {total:,} rows" if len(rows) < total else f"{total:,} rows"
    return f"Source: {query.purpose} ({shown}). Values: {', '.join(_humanize(c) for c in spec.y)}."


def chart_series(spec: ChartSpec, query: QueryOutput) -> tuple[list[str], list[tuple[str, list[float | None]]]]:
    """The category labels and the (name, values) of each series: what PowerPoint and Excel draw natively."""
    rows, _ = chart_rows(spec, query)
    labels = _labels([row.get(spec.x) for row in rows])
    return labels, [(_humanize(c), [_number(row.get(c)) for row in rows]) for c in spec.y]


def chart_colors(spec: ChartSpec, query: QueryOutput) -> tuple[list[str], list[str] | None]:
    """(a hex colour per series, a hex colour per bar or None): the same colours in every export."""
    rows, _ = chart_rows(spec, query)
    return series_colors(spec, PALETTE), point_colors(spec, rows)


# -- helpers ----------------------------------------------------------------------------------


def _number(value: JsonScalar) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _labels(values: list[JsonScalar]) -> list[str]:
    """Readable category labels: dates without a time, months as 2026-01 when every day is the 1st."""
    texts = ["" if v is None else str(v) for v in values]
    days = [_ISO_DAY.match(t) for t in texts]
    if texts and all(days):
        dates = [m.group(1) for m in days]
        if all(d.endswith("-01") for d in dates):
            return [d[:7] for d in dates]
        return dates
    return [t if len(t) <= 26 else t[:25] + "…" for t in texts]


def _thin(labels: list[str], max_labels: int) -> list[str]:
    """Keep every n-th label so that at most max_labels show (the points stay)."""
    if len(labels) <= max_labels:
        return labels
    step = math.ceil(len(labels) / max_labels)
    return [label if i % step == 0 else "" for i, label in enumerate(labels)]


def _scale(low: float, high: float, ticks: int = 5) -> tuple[float, float, float]:
    """A value axis from low to high on round steps (1, 2, 2.5 or 5 times a power of ten)."""
    if high <= low:  # all values the same (often all 0): still an axis with a range
        high = low + (abs(low) or 1)
    span = high - low
    raw = span / ticks
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    return math.floor(low / step) * step, math.ceil(high / step) * step, step


def _short_number(value: float) -> str:
    size = abs(value)
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if size >= limit:
            return f"{value / limit:.1f}".rstrip("0").rstrip(".") + suffix
    return f"{value:.2f}".rstrip("0").rstrip(".") if size < 10 else f"{value:,.0f}"


def _humanize(name: str) -> str:
    text = name.replace("_", " ").strip()
    return text[:1].upper() + text[1:]
