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
- correlations: only for the column pairs the agents asked for. The Orchestrator
  decides from the question whether a relationship must be checked (e.g. "is late
  delivery related to review scores?"), the SQL Agent names the two result columns,
  and the Pearson correlation is computed here from at least 10 rows, so a claim
  that two measures are related rests on a computed number. Nothing is correlated
  by default: computing every pair produced numbers nobody asked for (a 1-5 review
  score against its own count of reviews gave r = -0.6 from 5 rows).
"""

import re
from collections.abc import Iterable
from decimal import Decimal

import pandas as pd

from app.datasource import QueryResult
from app.models.agent_outputs import Metric, to_json_scalar

MAX_NUMERIC_COLUMNS = 5
TREND_WINDOW = 3
MIN_ROWS_FOR_CORRELATION = 10
_TIME_NAME = re.compile(r"(month|date|day|week|year|quarter|period|time)", re.IGNORECASE)
_ID_NAME = re.compile(r"(^id$|_id$|_prefix$)", re.IGNORECASE)


def to_dataframe(result: QueryResult) -> pd.DataFrame:
    """Rows as a DataFrame, with Decimal columns converted to float."""
    frame = pd.DataFrame.from_records(result.rows, columns=result.columns)
    for column in frame.columns:
        if frame[column].map(lambda v: isinstance(v, Decimal)).any():
            frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("float64")
    return frame


def profile(
    prefix: str, frame: pd.DataFrame, correlate: Iterable[tuple[str, str]] = ()
) -> tuple[list[Metric], list[str]]:
    """Metrics and notes for one query result. `prefix` (e.g. "q1") keeps names unique.

    `correlate`: column pairs whose correlation was asked for; no other pair is correlated.
    """
    metrics, notes = _profile(prefix, frame)
    correlations, correlation_notes = _correlations(prefix, frame, list(correlate))
    return metrics + correlations, notes + correlation_notes


def _profile(prefix: str, frame: pd.DataFrame) -> tuple[list[Metric], list[str]]:
    notes: list[str] = []
    if frame.empty:
        return [], [f"{prefix}: the query returned no rows."]

    numeric = [
        c for c in frame.columns if _is_measure(frame[c]) and not _ID_NAME.search(str(c))
    ][:MAX_NUMERIC_COLUMNS]
    if not numeric:
        return [], [f"{prefix}: no numeric columns to measure; see the sample rows."]

    if len(frame) == 1:
        return [_metric(prefix, c, frame[c].iloc[0], c.replace("_", " ").strip().capitalize()) for c in numeric], notes

    time_column = _time_column(frame, numeric)
    labels = [c for c in frame.columns if c not in numeric and c != time_column and not _ID_NAME.search(str(c))]

    if time_column and not labels:
        metrics = _time_series(prefix, frame, time_column, numeric)
    else:
        if time_column:
            mixed = ", ".join(labels)
            notes.append(f"{prefix}: rows mix {time_column} with {mixed}; compare groups in the sample rows.")
        label = time_column or (labels[0] if labels else None)
        metrics = _groups(prefix, frame, label, numeric)
    return metrics, notes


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


def _correlations(prefix: str, frame: pd.DataFrame, pairs: list[tuple[str, str]]) -> tuple[list[Metric], list[str]]:
    """Pearson correlation of each requested pair of numeric columns across the rows."""
    metrics, notes = [], []
    for first, second in pairs:
        missing = [c for c in (first, second) if c not in frame.columns or not _is_measure(frame[c])]
        if missing:
            notes.append(f"{prefix}: no correlation of {first} and {second}: "
                         f"{', '.join(missing)} is not a numeric column of the result.")
            continue
        pair = frame[[first, second]].dropna()
        if len(pair) < MIN_ROWS_FOR_CORRELATION:
            notes.append(f"{prefix}: no correlation of {first} and {second}: only {len(pair)} rows, "
                         f"at least {MIN_ROWS_FOR_CORRELATION} are needed.")
            continue
        if pair[first].nunique() < 2 or pair[second].nunique() < 2:
            notes.append(f"{prefix}: no correlation of {first} and {second}: one of them does not vary.")
            continue
        r = float(pair[first].corr(pair[second]))
        strength = "strong" if abs(r) >= 0.7 else "moderate" if abs(r) >= 0.3 else "weak or none"
        direction = "" if abs(r) < 0.3 else (" positive" if r > 0 else " negative")
        metrics.append(Metric(
            name=f"{prefix}_corr_{first}_vs_{second}",
            value=round(r, 3),
            unit="r",
            description=f"Pearson correlation of {first} and {second} across {len(pair)} rows: "
                        f"{strength}{direction} (-1 to 1; |r| < 0.3 weak, 0.3-0.7 moderate, >= 0.7 strong)",
        ))
    return metrics, notes


def _is_measure(series: pd.Series) -> bool:
    return pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series)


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
