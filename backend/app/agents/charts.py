"""Charts of a run: the Insight Agent's choice, checked against the data, or our own suggestion.

The LLM only chooses (which query, which columns, which kind of chart); every
value on a chart is a value of the query's rows. The rule of Power BI Copilot,
Julius and Genie: the model picks the visual, the data draws it.

    check_charts(report.charts, queries)  -> the specs that can really be drawn
    resolve_chart(spec, queries)          -> one spec checked, or why it cannot be drawn
    suggest_charts(queries)               -> specs our code picks when the report chose none

A spec is dropped when its query or columns do not exist, when no y column is
numeric, or when the result has fewer than 2 rows (one number is a tile, not a chart).
"""

import re

from app.agents.chart_colors import check_colors
from app.models.agent_outputs import ChartSpec, JsonScalar, QueryOutput

MAX_CHARTS = 2
MIN_ROWS = 2
BAR_LIMIT = 12  # more categories than this read better as a horizontal bar chart

_DATE = re.compile(r"^\d{4}-\d{2}(-\d{2})?([T ][\d:.]+([+-]\d{2}:?\d{2}|Z)?)?$")
_ID_LIKE = re.compile(r"(^|_)(id|code|key|zip|prefix|year|month|day|week|hour|seq|rank)($|_)")


def check_charts(specs: list[ChartSpec], queries: list[QueryOutput]) -> list[ChartSpec]:
    """The specs that can be drawn, with the y columns that hold numbers (at most MAX_CHARTS).

    Colours that do not fit a chart are dropped (default colours), not the chart.
    """
    checked = []
    for spec in specs:
        chart = resolve_chart(spec, queries)
        if isinstance(chart, str) and spec.colors is not None:
            chart = resolve_chart(spec.model_copy(update={"colors": None}), queries)
        if isinstance(chart, ChartSpec):
            checked.append(chart)
    return checked[:MAX_CHARTS]


def resolve_chart(spec: ChartSpec, queries: list[QueryOutput], min_rows: int = MIN_ROWS) -> ChartSpec | str:
    """The spec with exact query and column names, or why it cannot be drawn.

    Names match without regard to case. y keeps only the number columns that are not x.
    min_rows: a filtered chart may have a single bar left.
    """
    query = next((q for q in queries if q.purpose.strip().lower() == spec.query.strip().lower()), None)
    if query is None:
        return f'There is no query "{spec.query}" in this analysis.'
    if len(query.rows_for_charts) < min_rows:
        return f'The result of "{query.purpose}" has fewer than {min_rows} rows: a chart needs more.'
    columns = {c.lower(): c for c in query.columns}
    x = columns.get(spec.x.strip().lower())
    if x is None:
        return f'The result of "{query.purpose}" has no column "{spec.x}".'
    y = [columns[c.strip().lower()] for c in spec.y if c.strip().lower() in columns]
    y = [c for c in dict.fromkeys(y) if c != x and is_numeric(query, c)]
    if not y:
        return f'None of {", ".join(spec.y)} is a number column of "{query.purpose}" other than the x column.'
    if not _enough_values(query, y, min_rows):
        return f'{", ".join(y)} has values in fewer than {min_rows} rows.'
    benchmark = columns.get((spec.benchmark or "").strip().lower())
    if spec.type != "line" or benchmark not in y or len(y) < 2:  # a dashed line needs one to compare it with
        benchmark = None
    resolved = spec.model_copy(update={"query": query.purpose, "x": x, "y": y, "benchmark": benchmark})
    return check_colors(resolved, query.rows_for_charts) or resolved


def suggest_charts(queries: list[QueryOutput], evidence: list[str] = ()) -> list[ChartSpec]:
    """One chart per query that has a label column and a number column, the first MAX_CHARTS of them.

    The measure: a column that the findings' evidence names (q1_late_rate_pct_peak -> late_rate_pct)
    when there is one, else the first number column that is not an ID.
    """
    cited = " ".join(evidence).lower()
    charts: list[ChartSpec] = []
    for query in queries:
        rows = query.rows_for_charts
        if len(rows) < MIN_ROWS:
            continue
        dates = [c for c in query.columns if is_date(query, c)]
        labels = [c for c in query.columns if c not in dates and not is_numeric(query, c)]
        x = (dates or labels or [None])[0]
        if x is None:
            continue
        numbers = [c for c in query.columns if c != x and is_numeric(query, c)]
        measures = [c for c in numbers if not _ID_LIKE.search(c.lower())] or numbers
        measures.sort(key=lambda c: c.lower() not in cited)  # cited columns first, order kept otherwise
        if not measures or not _enough_values(query, measures[:1]):
            continue
        kind = "line" if x in dates else ("hbar" if len(rows) > BAR_LIMIT else "bar")
        charts.append(ChartSpec(query=query.purpose, type=kind, x=x, y=measures[:1],
                                title=f"{_label(measures[0])} by {_label(x)}"))
        if len(charts) == MAX_CHARTS:
            break
    return charts


def charts_for(chosen: list[ChartSpec], queries: list[QueryOutput], evidence: list[str] = ()) -> list[ChartSpec]:
    """The report's charts when any of them can be drawn, else our suggestion."""
    return check_charts(chosen, queries) or suggest_charts(queries, evidence)


def is_numeric(query: QueryOutput, column: str) -> bool:
    values = _values(query, column)
    return bool(values) and all(_is_number(v) for v in values)


def is_date(query: QueryOutput, column: str) -> bool:
    values = _values(query, column)
    return bool(values) and all(isinstance(v, str) and _DATE.match(v) for v in values)


def _enough_values(query: QueryOutput, columns: list[str], min_rows: int = MIN_ROWS) -> bool:
    """A chart needs at least min_rows rows with a number to draw (one point is no chart)."""
    filled = sum(1 for row in query.rows_for_charts if any(_is_number(row.get(c)) for c in columns))
    return filled >= min_rows


def _is_number(value: JsonScalar) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _values(query: QueryOutput, column: str) -> list[JsonScalar]:
    return [row.get(column) for row in query.rows_for_charts if row.get(column) is not None]


def _label(column: str) -> str:
    text = column.replace("_", " ").strip()
    return text[:1].upper() + text[1:]
