"""New numbers for a card: its approved SQL, about other days or only a part of the data. No AI.

    the SQL as it was approved (content)
      -> its dates moved with the data                (period.py)
      -> the filters put in                           (filter_sql.py)
      -> the Data Source Layer: SQL guard, read-only role, limits
      -> the same computation as in the analysis      -> CardResult

The daily refresh stores the result (refresh.py); a filter somebody only looks through does not
(filtering.py). A filter that does not fit a card leaves it as it is and is listed in the outcome.
"""

import datetime as dt
import logging
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future

from app.agents import analysis
from app.agents.charts import resolve_chart
from app.agents.sql_analysis import SAMPLE_ROWS
from app.datasets import DatasetCatalog, DatasetError
from app.datasource import DataSource, DataSourceConnectionError, DataSourceError, QueryResult
from app.models.agent_outputs import Metric, QueryOutput
from app.public_errors import internal_error

from .cards import Card
from .fields import SourceFields, around, days_of, read_fields
from .filter_sql import CannotFilterError, filter_by_dates, filter_by_values, row_unit
from .models import AppliedField, CardFilters, CardResult, FilterOutcome, SkippedFilter
from .period import move_sql, read_period

logger = logging.getLogger(__name__)

MAX_KEPT = 300  # results one Sources object keeps
KEEP_ERRORS = 30.0  # seconds
_METRIC = re.compile(r"^(q\d+)_(?:corr_(?P<pair>.+))?")
_OF_SEVERAL_ROWS = re.compile(r"_(latest|peak|max|min|mean)$")  # of a single row they are all its value


class CannotCalculateError(Exception):
    """Why there are no new numbers; the message is shown on the card."""


class Sources:
    """The data sources behind the cards. Two cards with the same SQL share one execution.

    keep_seconds: how long a result is used again. None: as long as this object lives (one refresh).
    """

    def __init__(self, datasets: DatasetCatalog, keep_seconds: float | None = None):
        self._datasets = datasets
        self._keep = keep_seconds
        self._results: OrderedDict[tuple[str, str], tuple[float, Future]] = OrderedDict()
        self._lock = threading.Lock()

    def open(self, dataset: str) -> tuple[DataSource, dt.date | None]:
        """The source and the newest day of its data."""
        days = self.days(dataset)
        return self._source(dataset), days[1] if days else None

    def days(self, dataset: str) -> tuple[dt.date, dt.date] | None:
        """The first and the newest day of its data. None: it has none, or does not say."""
        self._source(dataset)
        sql = self._datasets.get(dataset).coverage_sql()
        rows = self.run(dataset, sql).rows if sql else []
        if not rows or rows[0][1] is None:
            return None
        first, last = (day.date() if isinstance(day, dt.datetime) else day for day in rows[0])
        return first, last

    def _source(self, dataset: str) -> DataSource:
        try:
            return self._datasets.data_source(dataset)
        except DatasetError:
            raise CannotCalculateError("Its data source was removed.") from None

    def fields(self, dataset: str) -> SourceFields:
        """What this data source can be filtered by."""
        try:
            return read_fields(self._datasets.get(dataset), self._datasets.data_source(dataset))
        except DatasetError:
            raise CannotCalculateError("Its data source was removed.") from None
        except DataSourceError as exc:
            raise CannotCalculateError(internal_error(logger, "The data source is not reachable", exc)) from None

    def run(self, dataset: str, sql: str) -> QueryResult:
        """A failure is kept too: the other cards do not wait for the same dead source again."""
        key = (dataset, sql)
        with self._lock:
            at, answer = self._results.get(key, (0.0, None))
            ours = answer is None or self._too_old(at, answer)
            if ours:  # the others who want the same wait for our answer
                answer = Future()
                self._results[key] = (time.monotonic(), answer)
                self._results.move_to_end(key)
                while len(self._results) > MAX_KEPT:
                    self._results.popitem(last=False)
        if ours:
            try:
                answer.set_result(self._execute(dataset, sql))
            except BaseException as exc:
                answer.set_exception(exc)
        result = answer.result()
        if isinstance(result, CannotCalculateError):
            raise result
        return result

    def forget(self) -> None:
        """Read everything again, e.g. after a refresh found new data."""
        with self._lock:
            self._results.clear()

    def _too_old(self, at: float, answer: Future) -> bool:
        if self._keep is None or not answer.done():
            return False
        failed = answer.exception() is not None or isinstance(answer.result(), CannotCalculateError)
        return time.monotonic() - at > (KEEP_ERRORS if failed else self._keep)

    def _execute(self, dataset: str, sql: str) -> QueryResult | CannotCalculateError:
        try:
            return self._datasets.data_source(dataset).execute_query(sql)
        except DataSourceConnectionError as exc:  # the driver's message names hosts: log it, do not show it
            return CannotCalculateError(internal_error(logger, "The data source is not reachable", exc))
        except DataSourceError as exc:
            return CannotCalculateError(f"Its query failed: {exc}")


def calculate(card: Card, filters: CardFilters, sources: Sources) -> CardResult:
    """The numbers of a card now. Raises CannotCalculateError."""
    query, dataset = card.content.query, card.row.dataset
    source, newest = sources.open(dataset)
    # A card that stays as it is keeps the period it shows, also when a filter runs its query again.
    data_end = newest if card.mode == "rolling" else card.data_end
    sql, outcome = query.sql, FilterOutcome()
    if card.rolling.move is not None:
        if data_end is None:
            raise CannotCalculateError("The data source has no data.")
        sql = move_sql(sql, source.sql_dialect, card.rolling.move, data_end)
    if filters:
        sql, outcome = apply_filters(sql, source.sql_dialect, card, filters, sources.fields(dataset),
                                     sources.days(dataset))
        if not outcome.applied and card.mode == "fixed" and not card.outcome.applied:
            return CardResult(query=card.now.query, metric=card.now.metric, at=card.data_at, data_end=card.data_end,
                              tried_at=_now(), filters=filters, outcome=outcome)
    rows = sources.run(dataset, sql)
    if rows.row_count >= source.max_rows and not query.hit_row_limit:
        raise CannotCalculateError(f"The result has more than {source.max_rows:,} rows now, so it would be cut.")
    output = QueryOutput.from_query_result(query.purpose, rows, sample_size=SAMPLE_ROWS)
    metric = None
    if card.content.chart is not None:
        output = _drawable(card, output, filtered=outcome.applied)
    else:
        metric = _same_metric(card.content.metric, rows, filtered=outcome.applied)
        output = output.model_copy(update={"sample_rows": [], "chart_rows": []})  # like when it was added
    result = CardResult(query=output, metric=metric, at=_now(), data_end=data_end, tried_at=_now(),
                        filters=filters, outcome=outcome)
    same_filters = (card.result.filters if card.result else CardFilters()) == filters
    if metric is not None and same_filters:  # with other filters, the value before is no comparison
        shown = card.now.metric
        if metric.value != shown.value:
            return result.model_copy(update={"previous": shown, "previous_end": card.data_end})
        if card.result:
            return result.model_copy(update={
                "previous": card.result.previous, "previous_end": card.result.previous_end})
    return result


def apply_filters(sql: str, dialect: str, card: Card, filters: CardFilters, source: SourceFields,
                  data: tuple[dt.date, dt.date] | None) -> tuple[str, FilterOutcome]:
    """The SQL with every filter that fits, and which ones did not. data: its first and its newest day."""
    outcome = FilterOutcome()
    newest = data[1] if data else None
    if filters.date is not None:
        try:
            if card.mode == "fixed" and card.rolling.why_not is None and not filters.own_date:
                raise CannotFilterError("It is set to stay as it is.")
            if reason := read_period(card.content.query.sql, dialect).fixed_because:
                raise CannotFilterError(reason)
            days = days_of(filters.date, newest)
            if days is None:
                raise CannotFilterError("Its data source does not say how new its data is.")
            if unit := row_unit(sql, dialect, source.views):  # its rows are whole months, so it shows whole months
                days = around(days[0], unit)[0], around(days[1], unit)[1]
            sql = filter_by_dates(sql, dialect, source.views, *days)
            start, end = days
            if filters.date.preset == "all_dates":
                start, end = data
            outcome.start, outcome.end = start, min(end, newest) if newest and newest >= start else end
        except CannotFilterError as exc:
            outcome.skipped.append(SkippedFilter(filter="date", label="Date", why=str(exc)))
    for wanted in filters.fields:
        field = source.fields.get(wanted.field)
        label = field.label if field else wanted.field.replace("_", " ").capitalize()
        try:
            if field is None:
                raise CannotFilterError("Its data source does not have this field.")
            sql = filter_by_values(sql, dialect, source.views, field.columns, wanted.values)
            outcome.fields.append(AppliedField(field=field.name, label=label, values=list(wanted.values)))
        except CannotFilterError as exc:
            outcome.skipped.append(SkippedFilter(filter=wanted.field, label=label, why=str(exc)))
    return sql, outcome


def _drawable(card: Card, output: QueryOutput, *, filtered: bool) -> QueryOutput:
    """The rows, when the chart can be drawn from them. Filters may leave one bar, or nothing."""
    rows = output.rows_for_charts
    if filtered and not any(row.get(y) is not None for row in rows for y in card.content.chart.y):
        return output.model_copy(update={"sample_rows": [], "chart_rows": []})
    for chart in filter(None, [card.content.chart, card.edit.chart]):
        # Without colours: a highlighted category can be missing for a day, the chart then has the default ones.
        problem = resolve_chart(chart.model_copy(update={"colors": None}), [output], *([1] if filtered else []))
        if isinstance(problem, str):
            raise CannotCalculateError(f"The new result cannot be drawn. {problem}")
    return output


def _same_metric(metric: Metric, rows: QueryResult, *, filtered: bool) -> Metric:
    """The number of the same name, computed from the new rows as the analysis did it."""
    name = _METRIC.match(metric.name)
    prefix, pair = (name.group(1), name.group("pair")) if name else ("q1", None)
    # q1_corr_price_vs_rating: the correlation was asked for, so it is asked for again.
    pairs = [tuple(pair.split("_vs_", 1))] if pair and "_vs_" in pair else []
    metrics, _ = analysis.profile(prefix, analysis.to_dataframe(rows), pairs)
    by_name = {m.name: m for m in metrics}
    found = by_name.get(metric.name)
    if found is None and filtered and rows.row_count == 1:  # e.g. the highest month, when only one month is left
        single = by_name.get(_OF_SEVERAL_ROWS.sub("", metric.name))
        found = single and single.model_copy(update={"name": metric.name})
    if found is not None and found.value is not None:
        return found
    if filtered and (rows.row_count == 0 or found is not None or not metrics):
        about_other_days = re.search(r"\d", metric.description or "")
        return metric.model_copy(update={"value": None, "description": None if about_other_days else metric.description})
    raise CannotCalculateError("The new result does not have this number.")


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
