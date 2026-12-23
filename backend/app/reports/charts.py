"""Charts in the PDF report, drawn with ReportLab's own graphics (vector, no extra package).

The chart specs come from the run (app/agents/charts.py): the Insight Agent's
choice checked against the data, or our code's suggestion. Every value drawn here
is a value of the query's stored rows (QueryOutput.rows_for_charts).

Colours: the interface's green first, then orange, blue, violet and magenta. Every pair of
the five was checked for colour-blind separation (dataviz palette validator); the legend and
the axis labels carry identity too, so colour is never the only cue.

A line chart whose rows have a category beside the date (sales by month and branch) gets one
line per category (plot()). frontend/src/state/charts.js has the same rule.
"""

import math
import re
from typing import NamedTuple

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.shapes import Drawing, String
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.lib import colors

from app.agents.chart_colors import line_colors, point_colors, series_colors
from app.models.agent_outputs import ChartSpec, JsonScalar, QueryOutput

PALETTE = ["#0f7a50", "#f47230", "#257de0", "#631bba", "#be45a7"]  # the default series colours, as in the interface
AXIS = colors.HexColor("#56615b")
GRID = colors.HexColor("#e1e6e3")
FONT = "Sans"

BAR_ROWS = 15  # bars beyond this are left out (the caption says so)
HEIGHT = 190
MAX_LINES = len(PALETTE)  # of a line per category: more cannot be told apart
MARKER_ROWS = 40
LEGEND_ENTRY = 110  # width of a legend entry
LEGEND_ROW = 14
HBAR_ROW = 15  # height of one horizontal bar row
_ISO_DAY = re.compile(r"^(\d{4}-\d{2}-\d{2})([T ].*)?$")
_PERIOD = re.compile(r"^\d{4}-\d{2}")


class Series(NamedTuple):
    """One line, or the bars of one colour."""

    name: str
    values: list[float | None]
    color: str  # hex
    dashed: bool = False


class Plot(NamedTuple):
    """What a chart draws."""

    labels: list[str]
    series: list[Series]
    by: list[str] = []  # the columns with the categories, when each has its own line


def chart_rows(spec: ChartSpec, query: QueryOutput) -> tuple[list[dict[str, JsonScalar]], int]:
    """The rows the chart shows and how many rows the result has in all."""
    rows = query.rows_for_charts
    total = max(query.row_count, len(rows))
    return (rows if spec.type == "line" else rows[:BAR_ROWS]), total


def plot(spec: ChartSpec, query: QueryOutput) -> Plot:
    """The labels and series of a chart: one series per value column, or one line per category."""
    rows, _ = chart_rows(spec, query)
    by = split_columns(spec, query)
    if not by:
        return Plot(_labels([row.get(spec.x) for row in rows]),
                    [Series(_humanize(column), [_number(row.get(column)) for row in rows], color, column == spec.benchmark)
                     for column, color in zip(spec.y, series_colors(spec, PALETTE), strict=True)])
    value, benchmark, _ = split_values(spec)
    cells: dict[str, dict[JsonScalar, dict[str, JsonScalar]]] = {}
    for row in rows:
        cells.setdefault(_group(row, by), {})[row.get(spec.x)] = row

    def size(name: str) -> float:
        return sum(abs(_number(row.get(value)) or 0) for row in cells[name].values())

    # The largest ones, then by name: a line keeps its colour when the numbers change.
    names = sorted(cells, key=lambda name: (name.lower(), name))
    kept = set(sorted(names, key=size, reverse=True)[:MAX_LINES])
    periods = _in_order([row.get(spec.x) for row in rows])

    def values(name: str, column: str) -> list[float | None]:
        return [_number(cells[name].get(period, {}).get(column)) for period in periods]

    series: list[Series] = []
    for name, color in zip([n for n in names if n in kept], line_colors(spec, PALETTE), strict=False):
        series.append(Series(name, values(name, value), color))
        if benchmark:  # in the colour of its category
            series.append(Series(f"{name}, {_humanize(benchmark).lower()}", values(name, benchmark), color, dashed=True))
    return Plot(_labels(periods), series, by)


def split_values(spec: ChartSpec) -> tuple[str, str | None, list[str]]:
    """With a line per category: the value column, its benchmark, and the columns there is no room for."""
    benchmark = spec.benchmark if len(spec.y) > 1 and spec.benchmark in spec.y else None
    value, *others = [column for column in spec.y if column != benchmark]
    return value, benchmark, others


def split_columns(spec: ChartSpec, query: QueryOutput) -> list[str]:
    """The columns whose categories make the dates of a line chart repeat, e.g. ["branch"] for sales by
    month and branch. Empty: every date has one row, or no text column explains the repeats."""
    rows = query.rows_for_charts
    if spec.type != "line" or len({row.get(spec.x) for row in rows}) == len(rows):
        return []
    texts = [c for c in query.columns if c != spec.x and c not in spec.y and _is_category([row.get(c) for row in rows])]
    for columns in [*([c] for c in texts), texts]:
        if columns and len({(row.get(spec.x), _group(row, columns)) for row in rows}) == len(rows):
            return columns
    return []


def draw_chart(spec: ChartSpec, query: QueryOutput, width: float) -> Drawing:
    rows, _ = chart_rows(spec, query)
    drawn = plot(spec, query)
    labels = drawn.labels
    series = [s.values for s in drawn.series]
    palette = [colors.HexColor(s.color) for s in drawn.series]
    # One line per category: the dashed lines have the colour of their category, the caption explains them.
    entries = [s for s in drawn.series if not (drawn.by and s.dashed)] if len(series) > 1 else []
    legend_columns = max(1, int((width - 56) // LEGEND_ENTRY))
    legend_rows = math.ceil(len(entries) / legend_columns)
    legend_height = 2 + LEGEND_ROW * legend_rows if entries else 0
    per_bar = point_colors(spec, rows)  # one colour per bar (by value, highlight, diverging)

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
                if drawn.series[i].dashed:
                    chart.lines[i].strokeDashArray = [5, 3]
                elif len(labels) <= MARKER_ROWS:  # few points: dots show where the values are
                    chart.lines[i].symbol = makeMarker("FilledCircle", size=4.5, fillColor=palette[i],
                                                       strokeColor=colors.white, strokeWidth=0.8)
        else:
            chart.data = [[v if v is not None else 0 for v in s] for s in series]
            chart.barSpacing, chart.groupSpacing = 1, 6

    if spec.type != "line":
        for i in range(len(series)):
            chart.bars[i].fillColor = palette[i]
            chart.bars[i].strokeColor = None
        for i, color in enumerate(per_bar or []):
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

    if entries:
        legend = Legend()
        legend.x, legend.y = 46 if spec.type == "line" else chart.x, 6
        legend.alignment = "right"
        legend.columnMaximum = legend_rows
        legend.deltax = LEGEND_ENTRY
        legend.deltay = LEGEND_ROW
        legend.fontName, legend.fontSize, legend.fillColor = FONT, 7.5, AXIS
        legend.boxAnchor = "sw"
        legend.dx = legend.dy = 7
        legend.colorNamePairs = [(colors.HexColor(s.color), _short(s.name, 22)) for s in entries]
        drawing.add(legend)
    if not values:
        drawing.add(String(width / 2, height / 2, "No values to draw", fontName=FONT, fontSize=8,
                           fillColor=AXIS, textAnchor="middle"))
    return drawing


def chart_caption(spec: ChartSpec, query: QueryOutput) -> str:
    rows, total = chart_rows(spec, query)
    shown = f"first {len(rows)} of {total:,} rows" if len(rows) < total else f"{total:,} rows"
    source = f"Source: {query.purpose} ({shown})."
    by = split_columns(spec, query)
    if not by:
        return f"{source} Values: {', '.join(_humanize(c) for c in spec.y)}."
    value, benchmark, others = split_values(spec)
    groups = len({_group(row, by) for row in rows})
    most = f", the {MAX_LINES} largest of {groups}" if groups > MAX_LINES else ""
    return (f"{source} Values: {_humanize(value)}, one line per {' and '.join(_humanize(c).lower() for c in by)}{most}."
            + (f" Dashed: {_humanize(benchmark)}." if benchmark else "")
            + (f" Not drawn: {', '.join(_humanize(c) for c in others)}." if others else ""))


def bar_colors(spec: ChartSpec, query: QueryOutput) -> list[str] | None:
    """A hex colour per bar, or None: the same colours in every export."""
    rows, _ = chart_rows(spec, query)
    return point_colors(spec, rows)


# -- helpers ----------------------------------------------------------------------------------


def _is_category(values: list[JsonScalar]) -> bool:
    """A column of names: not of numbers, dates or periods."""
    known = [v for v in values if v is not None]
    return bool(known) and all(isinstance(v, str) for v in known) and not all(_PERIOD.match(v) for v in known)


def _group(row: dict[str, JsonScalar], columns: list[str]) -> str:
    return ", ".join("(empty)" if row.get(c) in (None, "") else str(row[c]) for c in columns)


def _in_order(values: list[JsonScalar]) -> list[JsonScalar]:
    """Each value once: dates and numbers ascending, anything else as it came."""
    once = list(dict.fromkeys(values))
    if all(isinstance(v, str) and _PERIOD.match(v) for v in once) or all(_number(v) is not None for v in once):
        return sorted(once)
    return once


def _short(text: str, length: int) -> str:
    return text if len(text) <= length else text[: length - 1] + "…"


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
