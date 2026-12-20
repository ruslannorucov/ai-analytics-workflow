"""Data Quality Agent: checks the data behind the answer. Code only, no LLM call.

It runs after the data agents and before the Insight Agent, which must take its
findings into account. The checks follow the common data quality dimensions
(completeness, uniqueness, validity, consistency, timeliness):

1. Result checks, on every row each query returned (state["query_rows"]):
   - row limit reached or no rows at all            (completeness, fail)
   - empty values in numeric columns                 (completeness, warning)
   - negative amounts or counts                      (validity, warning)
   - duplicate rows, or the same group twice         (uniqueness, warning)
   - missing days, weeks or months in a time series  (completeness, warning)
   - unusual values in a time series                 (consistency, info):
     a robust z-score from the median and the median absolute deviation (MAD),
     |z| > 3.5 (Iglewicz and Hoaglin), so one outlier cannot hide itself
2. Dataset checks from the template ([[quality_checks]]): SQL that counts rows
   with a known problem (duplicate payments, checks without a closing time, ...),
   like dbt tests or Soda checks. Only the checks for the views this run read run.
3. Freshness (timeliness): the latest day of data against the template's
   freshness_days.

A check that cannot run is reported (info), never stops the run. Statuses:
pass, info (worth knowing, not a problem), warning (may affect the answer),
fail (the answer is not reliable). Any fail makes the result needs_review.
"""

import datetime as dt
import logging
import re
from collections.abc import Iterable

import pandas as pd
from langchain_core.runnables import RunnableConfig

from app.datasource import DataSourceError
from app.models.agent_outputs import (
    AgentStatus,
    DataQualityOutput,
    NextAction,
    QualityCheck,
    QualityReport,
    QueryOutput,
)
from app.models.enums import NodeId

from .analysis import _time_column
from .base import Agent
from .context import AgentContext
from .state import WorkflowState

logger = logging.getLogger(__name__)

NODE = NodeId.DATA_QUALITY
EXAMPLES = 3  # examples named in one check's detail
OUTLIER_Z = 3.5
MIN_POINTS_FOR_OUTLIERS = 8
_AMOUNT = re.compile(r"(sales|revenue|amount|price|cost|count|orders|checks|qty|quantity|guests|items|total|"
                     r"value|tip|discount|payment|spend)", re.IGNORECASE)
_SIGNED = re.compile(r"(change|diff|delta|growth|_vs_|variance|margin|profit|corr)", re.IGNORECASE)


def run(state: WorkflowState, ctx: AgentContext, config: RunnableConfig) -> dict:
    analysis = state["sql_analysis"].payload
    rows = state.get("query_rows") or []
    checks: list[QualityCheck] = []
    for number, output in enumerate(analysis.queries, start=1):
        # Runs saved before this agent existed have no full rows: the sample is what there is.
        query_rows = rows[number - 1] if number - 1 < len(rows) else output.sample_rows
        checks += result_checks(f"q{number}: {output.purpose}", output, query_rows)

    tables = {table for query in state.get("sql_queries", []) for table in query.tables}
    checks += dataset_checks(ctx, tables)
    checks += freshness_check(ctx)

    report = QualityReport(checks=checks)
    counts = {status: report.count(status) for status in ("pass", "info", "warning", "fail")}
    summary = (f"{len(checks)} checks: {counts['pass']} passed, {counts['warning']} warnings, "
               f"{counts['fail']} failed, {counts['info']} notes.")
    for check in report.problems:
        ctx.log(NODE, f"{check.status.upper()}: {check.detail}", level="info" if check.status == "info" else "warning",
                check=check.name, dimension=check.dimension)
    ctx.log(NODE, summary)
    return {NODE: DataQualityOutput(
        status=AgentStatus.NEEDS_REVIEW if counts["fail"] else AgentStatus.COMPLETED,
        summary=summary,
        next_action=NextAction.CONTINUE,  # quality problems are reported, they do not stop the answer
        payload=report,
    )}


# -- 1. result checks -----------------------------------------------------------------------


def result_checks(scope: str, output: QueryOutput, rows: list[dict]) -> list[QualityCheck]:
    def check(name, dimension, status, detail, recommendation=None, failing_rows=None) -> QualityCheck:
        return QualityCheck(name=name, dimension=dimension, status=status, scope=scope, detail=detail,
                            recommendation=recommendation, failing_rows=failing_rows)

    if output.row_count == 0:
        return [check("rows_returned", "completeness", "fail", f"{scope} returned no rows.",
                      "Check the filters and the period: the answer has no data behind it.")]
    checks = [
        check("row_limit", "completeness", "fail",
              f"{scope} was cut at {output.row_count} rows; totals from it may be incomplete.",
              "Aggregate more in SQL or narrow the period.", output.row_count)
        if output.hit_row_limit else
        check("row_limit", "completeness", "pass", f"All {output.row_count} rows of {scope} were read."),
    ]
    frame = pd.DataFrame.from_records(rows, columns=output.columns)
    numeric = [c for c in frame.columns if _is_numeric(frame[c])]
    for column in numeric:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    keys = [c for c in frame.columns if c not in numeric]

    empty = {c: int(frame[c].isna().sum()) for c in numeric if frame[c].isna().any()}
    checks.append(
        check("empty_values", "completeness", "warning",
              "Empty values: " + ", ".join(f"{c} in {n} of {len(frame)} rows" for c, n in empty.items()) + ".",
              "Empty values are left out of sums and averages; say so when they matter.", sum(empty.values()))
        if empty else check("empty_values", "completeness", "pass", "No empty values in the numeric columns."))

    negative = {c: int((frame[c] < 0).sum()) for c in numeric
                if _AMOUNT.search(c) and not _SIGNED.search(c) and (frame[c] < 0).any()}
    checks.append(
        check("negative_values", "validity", "warning",
              "Negative values where they are not expected: "
              + ", ".join(f"{c} in {n} rows" for c, n in negative.items()) + ".",
              "Look for returns, refunds or corrections recorded as negative amounts.", sum(negative.values()))
        if negative else check("negative_values", "validity", "pass", "No unexpected negative amounts or counts."))

    duplicates = int(frame.duplicated().sum())
    repeated = int(frame.duplicated(subset=keys).sum()) if keys and numeric else 0
    if duplicates:
        checks.append(check("duplicate_rows", "uniqueness", "warning", f"{duplicates} rows of {scope} are exact "
                            "duplicates.", "Check the joins: a row counted twice inflates totals.", duplicates))
    elif repeated:
        checks.append(check("duplicate_rows", "uniqueness", "warning",
                            f"{repeated} rows repeat the same {', '.join(keys)}; totals may count a group twice.",
                            "Group by every key column, or check the joins.", repeated))
    else:
        checks.append(check("duplicate_rows", "uniqueness", "pass", "Every row is unique."))

    time_column = _time_column(frame, numeric)
    if time_column is not None:
        checks += _series_checks(check, frame, time_column, numeric, [k for k in keys if k != time_column])
    return checks


def _series_checks(check, frame: pd.DataFrame, time_column: str, numeric: list[str], keys: list[str]):
    """Gaps and unusual values in a time series, per group when there is one group column."""
    when = pd.to_datetime(frame[time_column], errors="coerce")
    if when.notna().sum() < 3 or when.isna().any():
        return []
    frame = frame.assign(_when=when)
    group = keys[0] if len(keys) == 1 else None
    groups = list(frame.groupby(group, dropna=False)) if group else [(None, frame)]

    missing: list[str] = []
    grain = None
    for name, part in groups:
        dates = pd.DatetimeIndex(sorted(part["_when"].unique()))
        grain = grain or _grain(dates)
        if grain is None or len(dates) < 3:
            continue
        expected = pd.date_range(dates[0], dates[-1], freq=grain)
        label = f" ({name})" if group else ""
        missing += [f"{day.date().isoformat()}{label}" for day in expected.difference(dates)]
    results = []
    if grain is not None:
        unit = {"D": "days", "W-MON": "weeks", "MS": "months"}.get(grain, "periods")
        results.append(
            check("missing_periods", "completeness", "warning",
                  f"{len(missing)} {unit} missing in the {time_column} series, e.g. {', '.join(missing[:EXAMPLES])}.",
                  "Check whether the business was closed or the data was not recorded (e.g. a POS outage); "
                  "averages and trends treat the gap as no activity.", len(missing))
            if missing else
            check("missing_periods", "completeness", "pass", f"No {unit} missing in the {time_column} series."))

    unusual: list[str] = []
    for column in numeric:
        for name, part in groups:
            values = part.sort_values("_when")
            series = pd.to_numeric(values[column], errors="coerce")
            if series.notna().sum() < MIN_POINTS_FOR_OUTLIERS:
                continue
            median = series.median()
            mad = (series - median).abs().median()
            if not mad:
                continue
            z = 0.6745 * (series - median) / mad
            label = f" ({name})" if group else ""
            for index in z[z.abs() > OUTLIER_Z].index:
                unusual.append(f"{column} on {values.loc[index, '_when'].date().isoformat()}{label} = "
                               f"{_number(series[index])} (typical {_number(median)})")
    if unusual:
        results.append(check("unusual_values", "consistency", "info",
                             f"{len(unusual)} unusual values: {'; '.join(unusual[:EXAMPLES])}.",
                             "Check whether they are real (a holiday, a promotion, a closure) or a data error "
                             "before drawing conclusions from them.", len(unusual)))
    return results


def _grain(dates: pd.DatetimeIndex) -> str | None:
    if len(dates) < 2:
        return None
    step = pd.Series(dates[1:] - dates[:-1]).median()
    if step == pd.Timedelta(days=1):
        return "D"
    if step == pd.Timedelta(days=7) and all(d.weekday() == 0 for d in dates):
        return "W-MON"
    if pd.Timedelta(days=28) <= step <= pd.Timedelta(days=31) and all(d.day == 1 for d in dates):
        return "MS"
    return None


# -- 2. dataset checks from the template ----------------------------------------------------


def dataset_checks(ctx: AgentContext, tables: Iterable[str]) -> list[QualityCheck]:
    if ctx.dataset is None:
        return []
    read = {table.lower() for table in tables}
    checks = []
    for spec in ctx.dataset.quality_checks:
        if not read & {view.lower() for view in spec.views}:
            continue  # this run did not read the views the check is about
        try:
            result = ctx.data_source.execute_query(spec.sql)  # a fixed template query, through the SQL guard
            failing = int(result.rows[0][0] or 0) if result.rows else 0
        except (DataSourceError, TypeError, ValueError) as exc:
            logger.warning("Quality check %s could not run: %s", spec.name, exc)
            checks.append(QualityCheck(name=spec.name, dimension=spec.dimension, status="info", scope="dataset",
                                       detail=f"The check for {spec.description} could not run."))
            continue
        checks.append(QualityCheck(
            name=spec.name, dimension=spec.dimension, scope="dataset", failing_rows=failing,
            status=spec.severity if failing else "pass",
            detail=f"{spec.description[:1].upper()}{spec.description[1:]}: {failing:,}." if failing
            else f"No {spec.description}.",
            recommendation=spec.recommendation if failing else None,
        ))
    return checks


# -- 3. freshness -----------------------------------------------------------------------------


def freshness_check(ctx: AgentContext, today: dt.date | None = None) -> list[QualityCheck]:
    dataset = ctx.dataset
    sql = dataset.coverage_sql() if dataset else None
    if not dataset or not dataset.freshness_days or sql is None:
        return []
    try:
        rows = ctx.data_source.execute_query(sql).rows
    except DataSourceError as exc:
        logger.warning("Freshness check could not run: %s", exc)
        return [QualityCheck(name="freshness", dimension="timeliness", status="info", scope="dataset",
                             detail="The freshness of the data could not be checked.")]
    last = rows[0][1] if rows else None
    if last is None:
        return []
    last = last.date() if isinstance(last, dt.datetime) else last
    age = ((today or dt.date.today()) - last).days
    if age > dataset.freshness_days:
        return [QualityCheck(
            name="freshness", dimension="timeliness", status="warning", scope="dataset", failing_rows=None,
            detail=f"The latest data is from {last.isoformat()}, {age} days ago; new data is expected at least "
                   f"every {dataset.freshness_days} days.",
            recommendation="Answers about recent days are missing the newest data; check the data feed.",
        )]
    return [QualityCheck(name="freshness", dimension="timeliness", status="pass", scope="dataset",
                         detail=f"The latest data is from {last.isoformat()} ({age} days ago).")]


# -- helpers -------------------------------------------------------------------------------------


def _is_numeric(series: pd.Series) -> bool:
    values = series.dropna()
    return len(values) > 0 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values)


def _number(value) -> str:
    value = float(value)
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:,.2f}"


DATA_QUALITY_AGENT = Agent(
    node_id=NODE,
    run=run,
    output_model=DataQualityOutput,
    step_input=lambda state: {
        "queries": [q.purpose for q in state["sql_analysis"].payload.queries],
        "views_read": sorted({t for q in state.get("sql_queries", []) for t in q.tables}),
    },
)
