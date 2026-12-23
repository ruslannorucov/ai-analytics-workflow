"""Puts a filter into the SQL of a card. Pure functions: no database, no AI.

    filter_by_values(sql, dialect, views, columns, ["Khatai"])   only the rows of these branches
    filter_by_dates(sql, dialect, views, start, end)             the same query about another period
    trace_output(sql, dialect, views, "month")                    the column of a view behind a result column

A filter has to act before the query sums anything, so it goes where the query reads a view:

    FROM restaurant_analytics.orders AS o
    FROM (SELECT * FROM restaurant_analytics.orders WHERE branch IN ('Khatai')) AS o

Everything after that is unchanged, and the result is what the query would give if the view held
only these rows. The filtered SQL goes through the SQL guard like every other query.

All or nothing: when one part of the query (a CTE, a branch of a UNION) reads a view without the
column, that part would stay whole, and a share or a ratio would mix filtered with unfiltered
numbers. Then the functions raise CannotFilterError, whose text says why, and the card stays as it is.

Dates are different, because most queries already have a period. filter_by_dates() replaces it.
A query that compares two periods has no single one to replace, so it is refused.
"""

import datetime as dt
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

from .period import UNITS, DateInSql, Unit, date_of

_COMPARISONS = (exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE)
_SAFETY_LIMIT = 500  # LIMIT 1000 comes from the SQL guard; LIMIT 10 is a top ten
_COMPARES = "It compares periods, so there is not one period to change."


class CannotFilterError(Exception):
    """Why the filter does not fit the query; the text is shown on the card."""


@dataclass(frozen=True)
class DateColumn:
    """A column that says when something happened."""

    name: str
    also: Mapping[str, Unit] = field(default_factory=dict)  # columns with the same date, e.g. {"purchase_month": "month"}


@dataclass(frozen=True)
class View:
    """What the filters need to know about a view of the data source."""

    columns: frozenset[str]
    dates: tuple[DateColumn, ...] = ()  # the first one is used when the query itself names none

    def date_column(self, name: str) -> tuple[str, Unit] | None:
        """The date column that `name` belongs to, and how exact `name` is."""
        for date in self.dates:
            if name == date.name:
                return date.name, "day"
            if name in date.also:
                return date.name, date.also[name]
        return None


Views = Mapping[str, View]  # by name, lower case


@dataclass(frozen=True)
class Origin:
    """Where a value of the result, or of a condition, comes from."""

    scope: Scope  # the SELECT that reads the view
    source: str  # the name of the view in that SELECT
    view: str
    column: str
    unit: Unit = "day"  # for a date: the unit it was cut to


@dataclass(frozen=True)
class _Bound:
    """A condition such as order_date >= '2026-09-01' in the WHERE of a query."""

    condition: exp.Expression
    literals: int  # how many dates it names
    dates: tuple[DateInSql, ...]
    column: exp.Column
    origin: Origin  # of the date column; unit: how exact the tested value is


def filter_by_values(sql: str, dialect: str, views: Views, columns: Mapping[str, str], values: Sequence[str]) -> str:
    """Keep the rows whose column has one of the values. columns: view -> its column of this field."""
    query = _Query(sql, dialect, views)
    targets = [(scope, name) for scope, name, view in query.reads() if view in columns]
    if not query.covered_by(targets):
        raise CannotFilterError("Its data does not have this field.")
    for scope, name in targets:
        _restrict(scope, name, exp.column(columns[_view_name(scope, name)]).isin(*values))
    return query.sql()


def filter_by_dates(sql: str, dialect: str, views: Views, start: dt.date, end: dt.date) -> str:
    """The query about the days from start to end, both included, in place of its own period."""
    query = _Query(sql, dialect, views)
    looks_back = query.looks_back()
    bounds = [(scope, found) for scope in query.scopes if (found := query.bounds(scope))]
    literals = [x for x in query.tree.find_all(exp.Literal) if date_of(x) and not _is_excluded_day(x)]
    if len(literals) != sum(bound.literals for _, found in bounds for bound in found):
        raise CannotFilterError(_COMPARES)  # some date is in a CASE, a FILTER or a label
    if looks_back:
        return _filter_rows(query, bounds, start, end)
    if len({span for _, found in bounds for span in _spans(found)}) > 1:
        raise CannotFilterError(_COMPARES)
    # A part without a period next to one that has it reads all days on purpose, e.g. the first
    # order of every customer. Without any period, every part gets the new one.
    if bounds and all(_only_selects(scope) for scope, _ in bounds):
        raise CannotFilterError("Its period only chooses what it counts, not the days it counts.")
    if bounds:
        for scope, found in bounds:
            _replace_bounds(scope, found, start, end)
        return query.sql()
    targets = []
    for scope in filter(lambda scope: not _only_selects(scope), query.scopes):
        dated = [(scope, name) for s, name, view in query.reads() if s is scope and view in views and views[view].dates]
        # One view is enough when they are joined: a payment made after midnight stays with its order.
        targets += next(([one] for one in dated if query.covered_by([one], [scope])), dated)
    if not query.covered_by(targets):
        raise CannotFilterError("It has no date that the filter knows.")
    for scope, name in targets:
        column = views[_view_name(scope, name)].dates[0].name
        if _seeks_first_or_last(scope, name, column):
            raise CannotFilterError("It looks for the first or the last day itself.")
        _restrict(scope, name, _within(exp.column(column), start, end))
    return query.sql()


def _filter_rows(query: "_Query", bounds: list[tuple[Scope, list[_Bound]]], start: dt.date, end: dt.date) -> str:
    """Each month next to the same month a year before: choose among the finished rows.

    Filtered data would have no year before. So the query reads all days, and only the rows of the chosen
    period are kept. start and end: the ends of whole units (row_unit).
    """
    name, _ = query.date_of_rows()
    if not all(query.is_by_date(scope) for scope, _ in bounds) or any(
            not isinstance(window.this, (exp.Lag, exp.Lead)) for window in query.tree.find_all(exp.Window)):
        raise CannotFilterError(_COMPARES)  # a total of its period would become one of all days
    for _, found in bounds:
        for bound in found:
            _drop(bound.condition)
    order = query.tree.args.get("order")
    descending = order is not None and bool(order.expressions[0].args.get("desc"))
    query.tree.set("order", None)
    query.tree.set("limit", None)  # the SQL guard sets it again
    rows = exp.select("*").from_(query.tree.subquery("compared")).where(_within(exp.column(name), start, end))
    return rows.order_by(exp.Ordered(this=exp.column(name), desc=descending)).sql(dialect=query.dialect, pretty=True)


def row_unit(sql: str, dialect: str, views: Views) -> Unit | None:
    """For a query that puts each period next to an earlier one: what a row stands for, e.g. a month.

    Its rows are finished, so only whole ones can be chosen. None: any other query.
    """
    query = _Query(sql, dialect, views)
    return query.date_of_rows()[1] if query.looks_back() else None


def trace_output(sql: str, dialect: str, views: Views, name: str) -> Origin | None:
    """The view and column behind a column of the result; None when it was calculated."""
    try:
        query = _Query(sql, dialect, views)
    except CannotFilterError:
        return None
    return query.output(query.scopes[-1], name)


class _Query:
    """A parsed query and the SELECTs it is made of (sqlglot calls them scopes), the outermost one last."""

    def __init__(self, sql: str, dialect: str, views: Views):
        self.dialect, self.views = dialect, views
        try:
            self.tree = sqlglot.parse_one(sql, read=dialect)
            self.scopes = traverse_scope(self.tree)
        except SqlglotError:
            raise CannotFilterError("Its query could not be read.") from None

    def sql(self) -> str:
        return self.tree.sql(dialect=self.dialect, pretty=True)

    def reads(self) -> Iterator[tuple[Scope, str, str]]:
        """Every place where the query reads a view: (SELECT, name of the view there, the view)."""
        for scope in self.scopes:
            for name in scope.selected_sources:
                if isinstance(scope.sources.get(name), exp.Table):
                    yield scope, name, _view_name(scope, name)

    # -- does a filter reach everything? ----------------------------------------------------------------

    def covered_by(self, targets: Iterable[tuple[Scope, str]], scopes: Sequence[Scope] | None = None) -> bool:
        """Whether no part of the result stays unfiltered when these views are restricted.

        WHERE id IN (SELECT ...) only chooses among rows that are filtered anyway, so it does not count.
        """
        restricted = {(id(scope), name) for scope, name in targets}
        states = [self._state(scope, restricted) for scope in scopes or self.scopes if not _only_selects(scope)]
        return True in states and False not in states

    def _state(self, scope: Scope, restricted: set[tuple[int, str]]) -> bool | None:
        """True: only filtered rows get through; False: others too; None: it reads no data."""
        if scope.set_operation_scopes:
            states = [self._state(part, restricted) for part in scope.set_operation_scopes]
            return False if False in states else True if True in states else None
        select = scope.expression
        if not isinstance(select, exp.Select) or select.args.get("from_") is None:
            return None

        def of(node: exp.Expression) -> bool | None:
            name = node.alias_or_name
            source = scope.sources.get(name)
            if isinstance(source, Scope):
                return self._state(source, restricted)
            return (id(scope), name) in restricted

        state = of(select.args["from_"].this)
        for join in select.args.get("joins") or []:
            joined, side = of(join.this), join.side.upper()
            if joined is None or state is None:
                state = joined if state is None else state
            elif side == "RIGHT":
                state = joined
            elif side == "FULL":
                state = state and joined
            elif side != "LEFT":
                state = state or joined
        return state

    # -- where a column comes from ------------------------------------------------------------------------

    def output(self, scope: Scope, name: str) -> Origin | None:
        """The origin of a result column of this SELECT."""
        select = scope.expression
        if not isinstance(select, exp.Select):
            return None  # a UNION: its rows come from several places
        for item in select.expressions:
            if item.is_star:
                sources = [item.table] if isinstance(item, exp.Column) else list(scope.selected_sources)
                if origin := self._in_sources(scope, sources, name):
                    return origin
            elif item.alias_or_name.lower() == name.lower():
                column, unit = _date_expression(item.unalias())
                return self._origin(scope, column, unit) if column is not None else None
        return None

    def _origin(self, scope: Scope, column: exp.Column, unit: Unit) -> Origin | None:
        origin = self._in_sources(scope, [column.table] if column.table else list(scope.selected_sources), column.name)
        return origin and replace(origin, unit=_coarser(unit, origin.unit))

    def _in_sources(self, scope: Scope, names: list[str], column: str) -> Origin | None:
        for name in names:
            source = scope.sources.get(name)
            if isinstance(source, Scope):
                if origin := self.output(source, column):
                    return origin
            elif isinstance(source, exp.Table):
                view = self.views.get(source.name.lower())
                if view and column.lower() in view.columns:
                    return Origin(scope, name, source.name.lower(), column.lower())
        return None

    # -- does it look at other periods? ------------------------------------------------------------------------

    def looks_back(self) -> bool:
        """Whether a row gets a value of another period: lag(), or a join with month - INTERVAL '1 year'."""
        if self.tree.find(exp.Lag, exp.Lead):
            return True
        for scope in self.scopes:
            select = scope.expression
            if not isinstance(select, exp.Select):
                continue
            joined = [on for join in select.args.get("joins") or [] if (on := join.args.get("on"))]
            if any(on.find(exp.Add, exp.Sub) for on in joined):  # also: this.year = before.year + 1
                return True
            where = select.args.get("where")
            equal = [c for c in _conditions(where.this) if isinstance(c, exp.EQ)] if where else []
            if any(self._is_shifted(scope, node) for part in (*equal, *select.expressions)
                   for node in part.find_all(exp.Add, exp.Sub)):
                return True
        return False

    def _is_shifted(self, scope: Scope, node: exp.Expression) -> bool:
        """month + INTERVAL '1 year', of a date that the filter knows."""
        if not isinstance(node, (exp.Add, exp.Sub)) or not isinstance(_uncast(node.expression), exp.Interval):
            return False
        column, unit = _date_expression(node.this)
        origin = self._origin(scope, column, unit) if column is not None else None
        return origin is not None and self.views[origin.view].date_column(origin.column) is not None

    def _is_of_one_row(self, scope: Scope, origin: Origin, limits: list[exp.Expression]) -> bool:
        """delivered_at > bought_at + INTERVAL '3 days': two dates of the same row, not a period."""
        columns = [column for limit in limits for column in limit.find_all(exp.Column)]
        others = [self._origin(scope, column, "day") for column in columns]
        return bool(others) and not any(limit.find(exp.Select) for limit in limits) and all(
            other and other.scope is origin.scope and other.source == origin.source for other in others)

    def is_by_date(self, scope: Scope) -> bool:
        """Whether the rows of a SELECT belong to a date, also to a shifted one."""
        items = scope.expression.expressions if isinstance(scope.expression, exp.Select) else []
        return self.date_output(scope) is not None or any(self._is_shifted(scope, _uncast(item.unalias())) for item in items)

    def date_output(self, scope: Scope) -> tuple[str, Unit] | None:
        """The first result column of a SELECT that is an event date, and what its values stand for."""
        if not isinstance(scope.expression, exp.Select):
            return None
        names = [name for item in scope.expression.expressions for name in (
            self._star(scope, item) if item.is_star else [item.alias_or_name])]
        for name in names:
            origin = self.output(scope, name)
            if origin and (known := self.views[origin.view].date_column(origin.column)):
                return name, _coarser(origin.unit, known[1])
        return None

    def _star(self, scope: Scope, item: exp.Expression) -> list[str]:
        """The columns behind * or c.*, of the SELECTs it reads."""
        names = [item.table] if isinstance(item, exp.Column) else list(scope.selected_sources)
        found = [source for name in names if isinstance(source := scope.sources.get(name), Scope)]
        return [column for source in found for column in source.expression.named_selects]

    def date_of_rows(self) -> tuple[str, Unit]:
        """The date column of the result. Raises when its rows cannot be chosen by date."""
        found = self.date_output(self.scopes[-1])
        limit = self.tree.args.get("limit")
        count = limit and (limit.args.get("expression") or limit.args.get("count"))
        top_n = limit is not None and not (count and count.name.isdigit() and int(count.name) >= _SAFETY_LIMIT)
        if found is None or top_n or self.tree.find(exp.TimeToStr):
            raise CannotFilterError(_COMPARES)
        return found

    # -- the period it has -----------------------------------------------------------------------------------

    def bounds(self, scope: Scope) -> list[_Bound]:
        """The conditions that limit a date. Raises when one of them is not a fixed date."""
        where = scope.expression.args.get("where") if isinstance(scope.expression, exp.Select) else None
        found = [self._bound(scope, condition) for condition in _conditions(where.this)] if where else []
        return [bound for bound in found if bound]

    def _bound(self, scope: Scope, condition: exp.Expression) -> _Bound | None:
        if isinstance(condition, exp.Between):
            tested, limits = condition.this, [condition.args["low"], condition.args["high"]]
        elif isinstance(condition, _COMPARISONS):
            tested, limits = condition.this, [condition.expression]
            if isinstance(_uncast(tested), exp.Literal):
                tested, limits = condition.expression, [condition.this]
        elif isinstance(condition, exp.In) and len(condition.expressions) == 1:
            tested, limits = condition.this, condition.expressions
        else:
            return None
        column, unit = _date_expression(tested)
        if column is None:
            return None
        origin = self._origin(scope, column, unit)
        known = self.views[origin.view].date_column(origin.column) if origin else None
        dates = [date_of(literal) if isinstance(literal := _uncast(limit), exp.Literal) else None for limit in limits]
        if not all(dates):
            is_join = isinstance(condition, exp.EQ) and (
                isinstance(limits[0], exp.Column) or self._is_shifted(scope, _uncast(limits[0])))
            if known is None or is_join or self._is_of_one_row(scope, origin, limits):
                return None
            raise CannotFilterError("It counts its days back from the newest one itself.")
        if known is None:
            raise CannotFilterError(
                f"Its period is about {column.name.replace('_', ' ')}, which the date filter does not know.")
        if isinstance(condition, (exp.EQ, exp.In)):  # one day, or one month: both ends
            [day] = dates
            dates = [replace(day, role="start"), day]
        name, exact = known
        return _Bound(condition, len(limits), tuple(dates), column,
                      replace(origin, column=name, unit=_coarser(origin.unit, exact)))


# -- changing the query ------------------------------------------------------------------------------------


def _restrict(scope: Scope, name: str, condition: exp.Expression) -> None:
    """Let this SELECT read only the rows of a view that meet the condition."""
    table = scope.sources[name]
    for column in scope.columns:  # restaurant_analytics.orders.branch: the name in front is an alias from now on
        if column.table == name:
            column.set("db", None)
            column.set("catalog", None)
    view = table.copy()
    view.set("alias", None)
    table.replace(exp.select("*").from_(view).where(condition).subquery(name))


def _replace_bounds(scope: Scope, bounds: list[_Bound], start: dt.date, end: dt.date) -> None:
    columns, origins = {}, {}
    for bound in bounds:
        _drop(bound.condition)
        if bound.origin.unit == "day":
            columns[bound.column.sql()] = bound.column
        else:  # month >= '2026-09-01': a period that starts within a month has to act on the days behind it
            origins[id(bound.origin.scope), bound.origin.source] = bound.origin
    for column in columns.values():
        scope.expression.where(_within(column.copy(), start, end), copy=False)
    for origin in origins.values():
        _restrict(origin.scope, origin.source, _within(exp.column(origin.column), start, end))


def _drop(condition: exp.Expression) -> None:
    """Take one of the conditions of a WHERE away."""
    parent = condition.parent
    if isinstance(parent, exp.And):
        parent.replace(parent.expression if parent.this is condition else parent.this)
    elif isinstance(parent, exp.Paren):
        _drop(parent)
    else:
        parent.pop()  # the WHERE itself: it had no other condition


def _within(column: exp.Expression, start: dt.date, end: dt.date) -> exp.Expression:
    def day(value: dt.date) -> exp.Expression:
        return exp.cast(exp.Literal.string(value.isoformat()), "date")

    return exp.and_(exp.GTE(this=column, expression=day(start)),
                    exp.LT(this=column.copy(), expression=day(end + dt.timedelta(days=1))))


# -- reading it ----------------------------------------------------------------------------------------------


def _view_name(scope: Scope, name: str) -> str:
    return scope.sources[name].name.lower()


def _only_selects(scope: Scope) -> bool:
    node = scope.expression.parent
    while node is not None:
        if isinstance(node, (exp.In, exp.Exists)):
            return True
        node = node.parent
    return False


def _conditions(node: exp.Expression) -> Iterator[exp.Expression]:
    """The parts of a AND b AND (c AND d)."""
    if isinstance(node, exp.And):
        yield from _conditions(node.this)
        yield from _conditions(node.expression)
    elif isinstance(node, exp.Paren):
        yield from _conditions(node.this)
    else:
        yield node


def _uncast(node: exp.Expression) -> exp.Expression:
    while isinstance(node, (exp.Cast, exp.Paren)):
        node = node.this
    return node


def _date_expression(node: exp.Expression) -> tuple[exp.Column | None, Unit]:
    """The column in date_trunc('month', order_date)::date, and the unit it is cut to. None: something else."""
    unit: Unit = "day"
    while not isinstance(node, exp.Column):
        if isinstance(node, (exp.TimestampTrunc, exp.DateTrunc)):
            cut = node.text("unit").lower()
            if cut not in UNITS:
                return None, unit
            unit = _coarser(unit, cut)
        elif isinstance(node, exp.TimeToStr):
            if "%d" not in node.text("format"):
                unit = _coarser(unit, "month")
        elif not isinstance(node, (exp.Cast, exp.Paren, exp.Date, exp.TsOrDsToDate)):
            return None, unit
        node = node.this
    return node, unit


def _coarser(a: Unit, b: Unit) -> Unit:
    return max(a, b, key=UNITS.index)


def _spans(bounds: list[_Bound]) -> Iterator[tuple[dt.date | None, dt.date | None]]:
    """The first and the last day that a query sets for each of its date columns."""
    for column in {(bound.origin.source, bound.origin.column) for bound in bounds}:
        dates = [date for bound in bounds if (bound.origin.source, bound.origin.column) == column for date in bound.dates]
        yield (max((d.day for d in dates if d.role == "start"), default=None),
               min((d.last_day for d in dates if d.role == "end"), default=None))


def _is_excluded_day(literal: exp.Literal) -> bool:
    """order_date <> '2026-11-15': a day that is left out in every period."""
    node = literal
    while isinstance(node.parent, (exp.Cast, exp.Paren)):
        node = node.parent
    return isinstance(node.parent, exp.NEQ)


def _seeks_first_or_last(scope: Scope, name: str, column: str) -> bool:
    return any(found.name.lower() == column and found.table in ("", name)
               for node in scope.expression.find_all(exp.Min, exp.Max) for found in node.find_all(exp.Column))
