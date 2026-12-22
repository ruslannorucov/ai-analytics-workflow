"""Edits of a report's charts: what a person may change, checked by code before it is stored.

A person changes how the results are shown, never the results: the chart type,
which columns are drawn, the title, the caption, the order, and which charts
appear. Every chart must still be drawable from the run's stored query rows
(the same check as the Insight Agent's charts), so an edited report never shows
a number the analysis did not compute.
"""

from app.agents.charts import resolve_chart
from app.models.agent_outputs import ChartSpec, QueryOutput

MAX_EDIT_CHARTS = 4  # the agent picks up to 2; a person may add a few more from the same results


class ReportEditError(ValueError):
    """An edit that cannot be stored; the message says which chart and why."""


def check_edit(charts: list[ChartSpec], queries: list[QueryOutput]) -> list[ChartSpec]:
    """The charts with exact query and column names, or ReportEditError naming the first problem."""
    if len(charts) > MAX_EDIT_CHARTS:
        raise ReportEditError(f"A report has at most {MAX_EDIT_CHARTS} charts.")
    return [check_chart(chart, queries, f"Chart {number}") for number, chart in enumerate(charts, start=1)]


def check_chart(chart: ChartSpec, queries: list[QueryOutput], name: str) -> ChartSpec:
    """One chart with exact query and column names, or ReportEditError; name: what the message calls it."""
    result = resolve_chart(chart, queries)
    if isinstance(result, str):
        raise ReportEditError(f"{name}: {result}")
    if [c.lower() for c in result.y] != [c.lower() for c in chart.y]:
        dropped = [c for c in chart.y if c.lower() not in {y.lower() for y in result.y}]
        raise ReportEditError(f"{name}: {', '.join(dropped)} cannot be drawn (not a number column).")
    return result
