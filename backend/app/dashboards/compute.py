"""From the rows of the approved queries to the numbers of a dashboard. No database, no AI.

"Usual" is the average of the same weekday in the four weeks before the day shown:
restaurants sell very differently on a Monday and a Saturday, and a single earlier
Monday can be an exception itself.

The comparison is like for like:
- a branch without any sales on the day is named as missing and is in neither side,
  so a data gap does not look like a drop in sales;
- a branch without sales on some of the usual days is averaged over the days it has;
- a branch with fewer than MIN_USUAL_DAYS usual days (new, or the start of the data)
  is in the value, but not in the change.

Every measure is a sum, so branches and days are added. Ratios (average check) are
divided after adding. Sums are Decimal until the end: no rounding on the way.
"""

import datetime as dt
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from app.datasets import DashboardBreakdown, DashboardKpi, DashboardSpec
from app.models.agent_outputs import QualityCheck

from .models import (
    Breakdown,
    BreakdownItem,
    DashboardNumbers,
    DashboardQuery,
    KpiValue,
    ScopeNumbers,
    TrendPoint,
)

USUAL_WEEKS = 4
MIN_USUAL_DAYS = 2
TREND_DAYS = 28
TOLERANCE = Decimal("0.01")  # the parts of a total may differ from it by rounding

Rows = list[dict[str, Any]]
Measures = dict[str, Decimal]


def usual_days(day: dt.date) -> list[dt.date]:
    """The same weekday in the four weeks before, newest first."""
    return [day - dt.timedelta(weeks=week) for week in range(1, USUAL_WEEKS + 1)]


def query_sql(sql: str, day: dt.date) -> str:
    """Put the dates into an approved query. Only dates, as literals: no text from a user gets here."""
    usual = usual_days(day)
    return (sql.replace("{day}", _literal(day))
            .replace("{usual_days}", ", ".join(_literal(d) for d in usual))
            .replace("{first_day}", _literal(usual[-1])))


def compute(spec: DashboardSpec, day: dt.date, daily: Rows, breakdowns: dict[str, Rows],
            queries: list[DashboardQuery]) -> DashboardNumbers:
    """daily: the rows of spec.daily; breakdowns: the rows of each breakdown query, by its name."""
    data = _Daily(spec, day, daily)
    parts = {b.name: _Parts(b, breakdowns[b.name], data) for b in spec.breakdowns}

    def numbers(name: str | None, label: str, scopes: list[str]) -> ScopeNumbers:
        compared = [s for s in scopes if s in data.compared]
        return ScopeNumbers(
            name=name, label=label, has_data=any(s in data.reported for s in scopes),
            usual_days=min((len(data.usual_of[s]) for s in compared), default=0),
            kpis=[data.kpi(kpi, scopes, compared) for kpi in spec.kpis],
            trend=data.trend(scopes),
            breakdowns=[parts[b.name].show(scopes, compared) for b in spec.breakdowns],
        )

    trend = next(k for k in spec.kpis if k.name == spec.trend)
    checks = _checks(spec, data, parts)
    return DashboardNumbers(
        day=day, weekday=f"{day:%A}", usual_days=usual_days(day), trend_title=f"{trend.label}, last 4 weeks",
        scopes=[numbers(None, spec.all_label, data.scopes)] + [numbers(s, s, [s]) for s in data.scopes],
        missing=data.missing, not_compared=[s for s in data.scopes if s in data.reported and s not in data.compared],
        checks=checks, queries=queries,
        complete=bool(data.reported) and not data.missing and all(c.status != "fail" for c in checks),
    )


class _Daily:
    """The daily rows, by day and scope."""

    def __init__(self, spec: DashboardSpec, day: dt.date, rows: Rows):
        self.day = day
        self.trend_kpi = next(k for k in spec.kpis if k.name == spec.trend)
        self.rows: dict[tuple[dt.date, str], Measures] = {
            (_date(row["day"]), str(row["scope"])): {m: _decimal(row[m]) for m in spec.measures} for row in rows
        }
        self.scopes = sorted({scope for _, scope in self.rows})
        self.reported = {s for s in self.scopes if (day, s) in self.rows}
        self.usual_of = {s: [d for d in usual_days(day) if (d, s) in self.rows] for s in self.scopes}
        enough = {s for s in self.scopes if len(self.usual_of[s]) >= MIN_USUAL_DAYS}
        self.compared = self.reported & enough
        self.missing = sorted(enough - self.reported)

    def total(self, measure: str, scopes: Iterable[str], day: dt.date | None = None) -> Decimal | None:
        values = [self.rows[key][measure] for s in scopes if (key := (day or self.day, s)) in self.rows]
        return sum(values, Decimal()) if values else None

    def usual(self, measure: str, scopes: list[str]) -> Decimal | None:
        """The sum of every scope's own average over the usual days it has."""
        if not scopes:
            return None
        return sum((_mean([self.rows[(d, s)][measure] for d in self.usual_of[s]]) for s in scopes), Decimal())

    def kpi(self, kpi: DashboardKpi, scopes: list[str], compared: list[str]) -> KpiValue:
        def of(amount) -> Decimal | None:
            value = amount(kpi.measure)
            return _ratio(value, amount(kpi.per)) if kpi.per else value

        value = of(lambda m: self.total(m, scopes))
        usual = of(lambda m: self.usual(m, compared))
        like_for_like = of(lambda m: self.total(m, compared))
        return KpiValue(name=kpi.name, label=kpi.label, unit=kpi.unit, decimals=kpi.decimals,
                        value=_number(value), usual=_number(usual), change_pct=_change(like_for_like, usual))

    def trend(self, scopes: list[str]) -> list[TrendPoint]:
        kpi, points = self.trend_kpi, []
        for back in range(TREND_DAYS - 1, -1, -1):
            day = self.day - dt.timedelta(days=back)
            value = self.total(kpi.measure, scopes, day)
            if kpi.per:
                value = _ratio(value, self.total(kpi.per, scopes, day))
            points.append(TrendPoint(day=day, value=_number(value)))
        return points


class _Parts:
    """The rows of a breakdown query: a measure split by hour, dish, ..."""

    def __init__(self, spec: DashboardBreakdown, rows: Rows, daily: _Daily):
        self.spec, self.daily = spec, daily
        self.value: dict[str, Measures] = defaultdict(dict)  # scope -> item -> amount
        self.usual: dict[str, Measures] = defaultdict(dict)
        items = []
        for row in rows:
            scope, item = str(row["scope"]), row["item"]
            items.append(item)
            self.value[scope][str(item)] = _decimal(row["value"])
            days = len(daily.usual_of.get(scope, []))
            self.usual[scope][str(item)] = _decimal(row["usual_total"]) / days if days else Decimal()
        # The same items in the same order for every scope, so the axis does not change with the filter.
        rank = {item: i for i, item in enumerate(spec.order)}
        self.items = [str(i) for i in sorted(set(items), key=lambda i: (rank.get(str(i), len(rank)), i))]

    def show(self, scopes: list[str], compared: list[str]) -> Breakdown:
        items = []
        for item in self.items:
            value = self._sum(self.value, scopes, item)
            usual = self._sum(self.usual, compared, item) if compared else None
            change = _change(self._sum(self.value, compared, item), usual)
            items.append((value, BreakdownItem(item=item, value=_number(value), usual=_number(usual),
                                               change_pct=change)))
        if self.spec.top:
            items = sorted((i for i in items if i[0] > 0), key=lambda i: -i[0])[: self.spec.top]  # ties: by name
        return Breakdown(name=self.spec.name, title=self.spec.title, note=self.spec.note, chart=self.spec.chart,
                         unit=self.spec.unit, items=[item for _, item in items])

    def difference(self) -> Decimal | None:
        """How far the items of the day are from the total they must add up to."""
        if not self.spec.total_of:
            return None
        total = self.daily.total(self.spec.total_of, self.daily.scopes) or Decimal()
        return abs(total - sum((sum(v.values(), Decimal()) for v in self.value.values()), Decimal()))

    @staticmethod
    def _sum(amounts: dict[str, Measures], scopes: list[str], item: str) -> Decimal:
        return sum((amounts[s].get(item, Decimal()) for s in scopes if s in amounts), Decimal())


def _checks(spec: DashboardSpec, data: _Daily, parts: dict[str, _Parts]) -> list[QualityCheck]:
    what = spec.scope_label.lower()
    known = len(data.reported) + len(data.missing)
    checks = [
        QualityCheck(name="day_has_sales", dimension="completeness", scope="dataset", status="fail",
                     detail=f"No sales were recorded on {_long(data.day)}.",
                     recommendation="Check whether the business was closed or the data did not arrive.")
        if not data.reported else
        QualityCheck(name="scopes_reported", dimension="completeness", scope="dataset", status="warning",
                     failing_rows=len(data.missing),
                     detail=f"No sales from {', '.join(data.missing)}; {len(data.reported)} of {known} reported. "
                            f"Left out of the comparison.",
                     recommendation=f"Check whether the {what} was closed or its data did not arrive.")
        if data.missing else
        QualityCheck(name="scopes_reported", dimension="completeness", scope="dataset", status="pass",
                     detail=f"All {known} reported: {', '.join(sorted(data.reported))}."),
    ]
    short = {s: len(data.usual_of[s]) for s in data.scopes
             if s in data.reported and len(data.usual_of[s]) < USUAL_WEEKS}
    checks.append(
        QualityCheck(name="usual_days", dimension="completeness", scope="dataset", status="info",
                     detail=f"Fewer than {USUAL_WEEKS} earlier {data.day:%A}s to compare with: "
                            + ", ".join(f"{s} has {n}" for s, n in short.items()) + ".")
        if short else
        QualityCheck(name="usual_days", dimension="completeness", scope="dataset", status="pass",
                     detail=f"A usual {data.day:%A} is the average of the last {USUAL_WEEKS}."))
    off = {p.spec.title: d for p in parts.values() if (d := p.difference()) is not None and d > TOLERANCE}
    checks.append(
        QualityCheck(name="parts_add_up", dimension="consistency", scope="dataset", status="fail",
                     detail="The parts do not add up to the total: "
                            + ", ".join(f"{title} is off by {d:,.2f}" for title, d in off.items()) + ".",
                     recommendation="The data may have changed while it was read; refresh the dashboard.")
        if off else
        QualityCheck(name="parts_add_up", dimension="consistency", scope="dataset", status="pass",
                     detail="The parts add up to the totals."))
    return checks


# -- helpers -------------------------------------------------------------------------------------


def _literal(day: dt.date) -> str:
    return f"DATE '{day.isoformat()}'"


def _long(day: dt.date) -> str:
    return f"{day:%A}, {day.day} {day:%B %Y}"


def _date(value: dt.date) -> dt.date:
    return value.date() if isinstance(value, dt.datetime) else value


def _decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal()
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _mean(values: list[Decimal]) -> Decimal:
    return sum(values, Decimal()) / len(values)


def _ratio(value: Decimal | None, by: Decimal | None) -> Decimal | None:
    return value / by if value is not None and by else None


def _change(value: Decimal | None, usual: Decimal | None) -> float | None:
    if value is None or not usual or usual < 0:
        return None
    return float(round((value / usual - 1) * 100, 1))


def _number(value: Decimal | None) -> float | None:
    return None if value is None else float(round(value, 2))
