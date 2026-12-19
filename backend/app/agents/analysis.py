"""Pandas analysis of query results: turns rows into named, verifiable metrics.

The LLM writes SQL, but the numbers the Insight Agent may call "verified" are
computed here by plain Python code, not by the LLM. Each metric has a stable name
(q1_late_rate_latest, ...) that the Insight Agent must cite as evidence.

What is computed depends on the shape of the result:
- one row:                 every numeric column is a metric
- time series (one row per period, e.g. purchase_month):
                           latest value, previous value, change; average of the
                           last 3 periods against the 3 before; peak period
- grouped by a category (e.g. customer_state):
                           highest and lowest group, overall average
- time and category mixed: highest and lowest row (the Insight Agent reads the rows)
"""

import re
from decimal import Decimal

import pandas as pd

from app.datasource import QueryResult
from app.models.agent_outputs import Metric, to_json_scalar

MAX_NUMERIC_COLUMNS = 5
TREND_WINDOW = 3
_TIME_NAME = re.compile(r"(month|date|day|week|year|quarter|period|time)", re.IGNORECASE)
_ID_NAME = re.compile(r"(^id$|_id$|_prefix$)", re.IGNORECASE)


def to_dataframe(result: QueryResult) -> pd.DataFrame:
    """Rows as a DataFrame, with Decimal columns converted to float."""
    frame = pd.DataFrame.from_records(result.rows, columns=result.columns)
    for column in frame.columns:
        if frame[column].map(lambda v: isinstance(v, Decimal)).any():
            frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("float64")
    return frame


def profile(prefix: str, frame: pd.DataFrame) -> tuple[list[Metric], list[str]]:
    """Metrics and notes for one query result. `prefix` (e.g. "q1") keeps names unique."""
    notes: list[str] = []
    if frame.empty:
        return [], [f"{prefix}: the query returned no rows."]

    numeric = [
        c for c in frame.columns
        if pd.api.types.is_numeric_dtype(frame[c]) and not pd.api.types.is_bool_dtype(frame[c])
        and not _ID_NAME.search(str(c))
    ][:MAX_NUMERIC_COLUMNS]
    if not numeric:
        return [], [f"{prefix}: no numeric columns to measure; see the sample rows."]

    if len(frame) == 1:
        return [_metric(prefix, c, frame[c].iloc[0], "value of the single result row") for c in numeric], notes

    time_column = _time_column(frame, numeric)
    labels = [c for c in frame.columns if c not in numeric and c != time_column and not _ID_NAME.search(str(c))]

    if time_column and not labels:
        return _time_series(prefix, frame, time_column, numeric), notes
    if time_column:
        notes.append(f"{prefix}: rows mix {time_column} with {', '.join(labels)}; compare groups in the sample rows.")
    label = time_column or (labels[0] if labels else None)
    return _groups(prefix, frame, label, numeric), notes


def _time_column(frame: pd.DataFrame, numeric: list[str]) -> str | None:
    for column in frame.columns:
        if column in numeric:
            continue
        if pd.api.types.is_datetime64_any_dtype(frame[column]) or _TIME_NAME.search(str(column)):
            return column
    return None


def _time_series(prefix: str, frame: pd.DataFrame, time_column: str, numeric: list[str]) -> list[Metric]:
    series = frame.sort_values(time_column).reset_index(drop=True)
    periods = series[time_column].map(_scalar)
    latest, previous = periods.iloc[-1], periods.iloc[-2]
    metrics: list[Metric] = [
        Metric(name=f"{prefix}_periods", value=len(series), unit="periods",
               description=f"{time_column} from {periods.iloc[0]} to {latest}"),
    ]
    for column in numeric:
        values = series[column]
        metrics += [
            _metric(prefix, f"{column}_latest", values.iloc[-1], f"{column} in {latest}"),
            _metric(prefix, f"{column}_previous", values.iloc[-2], f"{column} in {previous}"),
            _change(prefix, f"{column}_change_vs_previous_pct", values.iloc[-2], values.iloc[-1],
                    f"change of {column} from {previous} to {latest}"),
        ]
        if len(series) >= 2 * TREND_WINDOW:
            recent = values.iloc[-TREND_WINDOW:].mean()
            before = values.iloc[-2 * TREND_WINDOW:-TREND_WINDOW].mean()
            window = f"{periods.iloc[-TREND_WINDOW]} to {latest}"
            metrics += [
                _metric(prefix, f"{column}_avg_last_{TREND_WINDOW}", recent, f"average of {column}, {window}"),
                _metric(prefix, f"{column}_avg_prior_{TREND_WINDOW}", before,
                        f"average of {column} in the {TREND_WINDOW} periods before"),
                _change(prefix, f"{column}_last_{TREND_WINDOW}_vs_prior_{TREND_WINDOW}_pct", before, recent,
                        f"change of the {TREND_WINDOW}-period average of {column}"),
            ]
        if values.notna().any():
            peak = values.idxmax()
            metrics.append(
                _metric(prefix, f"{column}_peak", values.iloc[peak], f"highest {column}, in {periods.iloc[peak]}")
            )
    return metrics


def _groups(prefix: str, frame: pd.DataFrame, label: str | None, numeric: list[str]) -> list[Metric]:
    metrics: list[Metric] = [Metric(name=f"{prefix}_groups", value=len(frame), unit="rows")]
    for column in numeric:
        values = frame[column]
        if not values.notna().any():
            continue
        high, low = values.idxmax(), values.idxmin()
        name_of = (lambda i: f" ({label} = {_scalar(frame[label].iloc[i])})") if label else (lambda i: "")
        metrics += [
            _metric(prefix, f"{column}_max", values.loc[high], f"highest {column}{name_of(high)}"),
            _metric(prefix, f"{column}_min", values.loc[low], f"lowest {column}{name_of(low)}"),
            _metric(prefix, f"{column}_mean", values.mean(), f"average {column} across rows (unweighted)"),
        ]
    return metrics


def _scalar(value):
    """A NumPy/Pandas value as a plain JSON-safe Python value."""
    if value is pd.NaT or (hasattr(value, "item") and pd.isna(value)):
        return None
    return to_json_scalar(value.item() if hasattr(value, "item") else value)


def _metric(prefix: str, name: str, value, description: str) -> Metric:
    scalar = _scalar(value)
    if isinstance(scalar, float):
        scalar = round(scalar, 4)
    return Metric(name=f"{prefix}_{name}", value=scalar, description=description)


def _change(prefix: str, name: str, before, after, description: str) -> Metric:
    before, after = _scalar(before), _scalar(after)
    if not isinstance(before, (int, float)) or not isinstance(after, (int, float)) or before == 0:
        value = None
    else:
        value = round((after - before) / abs(before) * 100, 2)
    return Metric(name=f"{prefix}_{name}", value=value, unit="%", description=description)
