"""DashboardService: when to compute a dashboard day, and where its snapshot is kept.

    view(id, day)
      -> which days have data (one small query, remembered for PERIOD_SECONDS)
      -> a good snapshot of that day exists: return it, no other query runs
      -> else run the approved queries read-only through the Data Source Layer,
         compute the numbers and save them as the snapshot of that day

A snapshot is computed again when the queries in the template changed, when it is
incomplete (a branch had not sent its sales yet) and RETRY_SECONDS passed, or on
refresh(). The key is (dashboard, day), so computing twice changes nothing: a night
job and a visitor can both ask for the same day.

When the analytics database cannot be reached, the newest snapshot is still shown.
"""

import datetime as dt
import hashlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from app.datasets import DashboardSpec, DashboardSql, DatasetCatalog, DatasetTemplate
from app.datasource import DataSourceConnectionError, QueryExecutionError, QueryTimeoutError
from app.history import DashboardSnapshot, RunRepository

from .compute import Rows, compute, query_sql
from .models import DashboardNumbers, DashboardQuery, DashboardSummary, DashboardView

logger = logging.getLogger(__name__)

COMPUTE_VERSION = 1  # raise it when compute.py changes what a snapshot holds
PERIOD_SECONDS = 300
RETRY_SECONDS = 600


class UnknownDashboardError(Exception):
    """No dataset has a dashboard with that id."""


class DayNotAvailableError(Exception):
    """The day has no data: before the first day, after the latest one, or there is no data at all."""


@dataclass(frozen=True)
class _Period:
    first: dt.date
    latest: dt.date


class DashboardService:
    def __init__(self, datasets: DatasetCatalog, repository: RunRepository,
                 today: Callable[[ZoneInfo], dt.date] = lambda zone: dt.datetime.now(zone).date()):
        self._datasets = datasets
        self._repository = repository
        self._today = today
        self._lock = threading.Lock()  # one computation at a time: a second visitor finds the snapshot
        self._periods: dict[tuple[str, dt.date], tuple[float, _Period]] = {}

    # -- public --------------------------------------------------------------------------

    def summaries(self) -> list[DashboardSummary]:
        """The dashboards of the datasets. Reads no company data."""
        latest = self._repository.latest_dashboard_snapshots()
        summaries = []
        for template in self._datasets.templates:
            if template.dashboard:
                snapshot = latest.get(template.dashboard.id)
                summaries.append(DashboardSummary(
                    id=template.dashboard.id, title=template.dashboard.title, dataset=template.id,
                    dataset_name=template.name, latest_day=snapshot.day if snapshot else None,
                    updated_at=snapshot.updated_at if snapshot else None,
                ))
        return summaries

    def view(self, dashboard_id: str, day: dt.date | None = None, *, refresh: bool = False) -> DashboardView:
        """One day of a dashboard (None: the latest day with data), computed when there is no good snapshot.

        Raises UnknownDashboardError, DayNotAvailableError, DataSourceError.
        """
        template, spec = self.find(dashboard_id)
        expected = self._today(ZoneInfo(spec.timezone)) - dt.timedelta(days=1)
        try:
            period = self._period(template, spec, expected, fresh=refresh)
            day = day or period.latest
            if not period.first <= day <= period.latest:
                raise DayNotAvailableError(
                    f"There is no data for {day.isoformat()}. The data covers {period.first.isoformat()} "
                    f"to {period.latest.isoformat()}.")
            snapshot = self._snapshot(template, spec, day, refresh)
        except (DataSourceConnectionError, QueryTimeoutError) as exc:
            if refresh:
                raise
            snapshot = self._stored(spec, day)
            if snapshot is None:
                raise
            logger.warning("Dashboard %s: showing the snapshot of %s, the data cannot be read now: %s",
                           dashboard_id, snapshot.day, exc)
            return self._show(template, spec, snapshot, _Period(snapshot.day, snapshot.day), expected,
                              "The database cannot be reached now. These are the last saved numbers.")
        return self._show(template, spec, snapshot, period, expected, _late(period.latest, expected))

    def find(self, dashboard_id: str) -> tuple[DatasetTemplate, DashboardSpec]:
        """The dashboard and the dataset it belongs to. Raises UnknownDashboardError."""
        for template in self._datasets.templates:
            if template.dashboard and template.dashboard.id == dashboard_id:
                return template, template.dashboard
        raise UnknownDashboardError(f"Dashboard {dashboard_id!r} not found.")

    # -- internals -----------------------------------------------------------------------

    def _period(self, template: DatasetTemplate, spec: DashboardSpec, expected: dt.date, fresh: bool) -> _Period:
        key = (spec.id, expected)
        known = self._periods.get(key)
        if known and not fresh and time.monotonic() - known[0] < PERIOD_SECONDS:
            return known[1]
        first, latest = self._datasets.data_source(template.id).execute_query(template.period_sql(expected)).rows[0]
        if latest is None:
            raise DayNotAvailableError("There is no data yet.")
        period = _Period(*(d.date() if isinstance(d, dt.datetime) else d for d in (first, latest)))
        self._periods = {key: (time.monotonic(), period),
                         **{k: v for k, v in self._periods.items() if k[0] != spec.id}}  # forget earlier days
        return period

    def _snapshot(self, template: DatasetTemplate, spec: DashboardSpec, day: dt.date, refresh: bool
                  ) -> DashboardSnapshot:
        version = _version(spec)
        asked = dt.datetime.now(dt.UTC)
        with self._lock:
            stored = self._repository.get_dashboard_snapshot(spec.id, day)
            if stored and stored.version == version:
                # A refresh is answered by a snapshot that another request saved while this one waited.
                age = (dt.datetime.now(dt.UTC) - stored.updated_at).total_seconds()
                good = stored.updated_at >= asked if refresh else stored.complete or age < RETRY_SECONDS
                if good:
                    return stored
            numbers = self._compute(template, spec, day)
            return self._repository.save_dashboard_snapshot(
                spec.id, day, template.id, version, numbers.model_dump(mode="json"), numbers.complete)

    def _compute(self, template: DatasetTemplate, spec: DashboardSpec, day: dt.date) -> DashboardNumbers:
        source = self._datasets.data_source(template.id)
        queries: list[DashboardQuery] = []

        def rows(name: str, query: DashboardSql) -> Rows:
            result = source.execute_query(query_sql(query.sql, day))  # SQL guard, read-only role, timeout
            if result.hit_row_limit:  # a cut result would give wrong totals: better no numbers than wrong ones
                raise QueryExecutionError(f"The {name} query of dashboard {spec.id} returned more than "
                                          f"{result.row_limit} rows.")
            queries.append(DashboardQuery(name=name, purpose=query.purpose, sql=result.sql,
                                          row_count=result.row_count, duration_ms=result.duration_ms))
            return result.to_records()

        daily = rows("daily", spec.daily)
        numbers = compute(spec, day, daily, {b.name: rows(b.name, b) for b in spec.breakdowns}, queries)
        logger.info("Dashboard %s computed for %s: %d queries, %d ms, complete: %s", spec.id, day, len(queries),
                    sum(q.duration_ms for q in queries), numbers.complete)
        return numbers

    def _stored(self, spec: DashboardSpec, day: dt.date | None) -> DashboardSnapshot | None:
        """A saved snapshot in the shape the page expects now, or None."""
        if day is None:
            snapshot = self._repository.latest_dashboard_snapshots().get(spec.id)
        else:
            snapshot = self._repository.get_dashboard_snapshot(spec.id, day)
        return snapshot if snapshot and snapshot.version == _version(spec) else None

    @staticmethod
    def _show(template: DatasetTemplate, spec: DashboardSpec, snapshot: DashboardSnapshot, period: _Period,
              expected: dt.date, notice: str | None) -> DashboardView:
        return DashboardView(
            id=spec.id, title=spec.title, dataset=template.id, dataset_name=template.name,
            scope_label=spec.scope_label, first_day=period.first, latest_day=period.latest, expected_day=expected,
            notice=notice, updated_at=snapshot.updated_at, numbers=DashboardNumbers.model_validate(snapshot.content),
        )


def _version(spec: DashboardSpec) -> str:
    """Changes when the queries or the layout in the template change, so old snapshots are computed again."""
    return hashlib.sha256(f"{COMPUTE_VERSION}:{spec.model_dump_json()}".encode()).hexdigest()[:16]


def _late(latest: dt.date, expected: dt.date) -> str | None:
    if latest >= expected:
        return None
    return f"Yesterday's data has not arrived yet. The latest day is {latest:%A}, {latest.day} {latest:%B %Y}."
