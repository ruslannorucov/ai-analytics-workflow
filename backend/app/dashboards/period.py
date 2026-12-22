"""The period of a stored query, and how it moves with the data. No database, no AI.

An analysis of "the last three months" stores SQL with fixed dates:

    WHERE order_date >= '2026-09-01' AND order_date < '2026-12-01'     (data up to 2026-11-30)

Running it again tomorrow would give the same three months for ever. So a refresh moves the
dates by as much as the newest day of the data moved since the analysis:

    read_period(sql, dialect)       the dates in the SQL, what they mean, and the grain
    plan_move(period, data_end)     how they move, and whether the period reached the newest data
    move_sql(sql, dialect, ...)     the same SQL with moved dates; nothing else changes

The step is the unit the query groups by. Sales per day move every day. Sales per month move when
a month is complete, or they would end with a month of one day that looks like a collapse;
if the analysis itself included the current month, the end moves with every new day.

Some SQL cannot be moved safely: EXTRACT(YEAR FROM d) = 2026, or a column named sales_oct,
which would show November under the name of October. Then `fixed_because` says why.
"""

import calendar
import datetime as dt
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

Unit = Literal["day", "week", "month", "quarter", "year"]
UNITS: tuple[Unit, ...] = ("day", "week", "month", "quarter", "year")  # finest first

_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})([T ]\d{2}:\d{2}.*)?$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_FORMAT_UNITS = (("day", ("%d", "%-d", "%j")), ("week", ("%W", "%V", "%U")), ("month", ("%m", "%-m", "%b", "%B")),
                 ("year", ("%Y", "%y")))
_WORDS = re.compile(r"[^\W\d_]+|\d+")
_MONTH_NAMES = frozenset(
    # English, with the short forms people put into column names
    "january february march april may june july august september october november december "
    "jan feb mar apr jun jul aug sep sept oct nov dec "
    # Azerbaijani, Turkish, Russian: the languages the analyses are asked in
    "yanvar fevral mart aprel iyun iyul avqust sentyabr oktyabr noyabr dekabr "
    "ocak şubat nisan mayıs haziran temmuz ağustos eylül ekim kasım aralık "
    "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь "
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
)
_COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In, exp.Between)


@dataclass(frozen=True)
class DateInSql:
    """One date of a query and its part in the period."""

    day: dt.date
    role: Literal["start", "end"]
    exclusive: bool = False  # an end that is not part of the period: order_date < '2026-12-01'
    whole_month: bool = False  # '2026-11', a month written as text

    @property
    def last_day(self) -> dt.date:
        """For an end: the last day it includes."""
        if self.exclusive:
            return self.day - dt.timedelta(days=1)
        return _month_end(self.day) if self.whole_month else self.day


@dataclass(frozen=True)
class SqlPeriod:
    dates: tuple[DateInSql, ...] = ()
    grain: Unit = "day"  # the finest period it groups by; day when it groups by none
    fixed_because: str | None = None  # why its dates cannot be moved

    @property
    def start(self) -> dt.date | None:
        return min((d.day for d in self.dates), default=None)

    @property
    def end(self) -> dt.date | None:
        """The last day it includes. None: it is open, up to the newest data."""
        ends = [d.last_day for d in self.dates if d.role == "end"]
        starts = [d.day for d in self.dates if d.role == "start"]
        if not ends or (starts and max(starts) > max(ends)):
            return None
        return max(ends)


@dataclass(frozen=True)
class Move:
    """How the dates of one query move when the newest day of the data does."""

    data_end: dt.date  # the newest day when the query was written
    unit: Unit
    whole_units: bool  # it ends with a complete unit, and moves when the next one is complete
    reaches_data: bool  # it ended with the newest data (or the last complete unit) of that time

    def day(self, date: DateInSql, data_end: dt.date) -> dt.date:
        """`date`, for data that now ends on `data_end`."""
        if self.unit == "day":
            return date.day + (data_end - self.data_end)
        if self.whole_units:
            steps = _complete(self.unit, data_end) - _complete(self.unit, self.data_end)
        else:
            if date.role == "end" and date.last_day == self.data_end and not date.whole_month:
                return data_end + dt.timedelta(days=int(date.exclusive))  # "until today"
            steps = _index(self.unit, data_end) - _index(self.unit, self.data_end)
        return _add(self.unit, date.day, steps)


# -- reading ---------------------------------------------------------------------------------------


@lru_cache(maxsize=512)
def read_period(sql: str, dialect: str) -> SqlPeriod:
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except SqlglotError:
        return SqlPeriod(fixed_because="Its query could not be read.")
    grain = _grain(tree)
    dates = tuple(date for literal in tree.find_all(exp.Literal) if (date := date_of(literal)))
    return SqlPeriod(dates=dates, grain=grain, fixed_because=_fixed_because(tree, dates, grain))


def names_a_period(text: str) -> bool:
    """Whether a question names its period ("October 2026"), so that it is not meant to move."""
    return any(_is_period_word(word) for word in _words(text))


def date_of(literal: exp.Literal) -> DateInSql | None:
    if not literal.is_string:
        return None
    text, whole_month = literal.this.strip(), False
    if _MONTH.match(text):
        text, whole_month = f"{text}-01", True
    found = _DATE.match(text)
    try:
        day = dt.date.fromisoformat(found.group(1)) if found else None
    except ValueError:  # '2026-13-40' is no date
        return None
    if day is None:
        return None
    node, parent = operand_of(literal)
    on_right = parent is not None and parent.args.get("expression") is node
    if isinstance(parent, (exp.GT, exp.GTE, exp.LT, exp.LTE)):
        is_start = isinstance(parent, (exp.GT, exp.GTE)) == on_right
        exclusive = not is_start and isinstance(parent, (exp.GT, exp.LT)) and _is_midnight(found.group(2))
        return DateInSql(day, "start" if is_start else "end", exclusive, whole_month)
    if isinstance(parent, exp.Between) and parent.args.get("low") is node:
        return DateInSql(day, "start", whole_month=whole_month)
    return DateInSql(day, "end", whole_month=whole_month)  # BETWEEN .. AND this, = this, IN (this)


def operand_of(node: exp.Expression) -> tuple[exp.Expression, exp.Expression | None]:
    """The node without its casts and brackets, as the operand it is, and what uses it."""
    while isinstance(node.parent, (exp.Cast, exp.Paren)):
        node = node.parent
    return node, node.parent


def _is_midnight(time: str | None) -> bool:
    return time is None or not re.search(r"[1-9]", re.split(r"[+Z]", time)[0])


def _grain(tree: exp.Expression) -> Unit:
    found: set[str] = set()
    for node in tree.find_all(exp.TimestampTrunc, exp.DateTrunc):
        found.add(node.text("unit").lower())
    for node in tree.find_all(exp.Extract):
        found.add(node.name.lower())
    for node in tree.find_all(exp.TimeToStr):
        text = node.text("format")
        found |= {next((unit for unit, codes in _FORMAT_UNITS if any(code in text for code in codes)), "")}
    return next((unit for unit in UNITS if unit in found), "day")


def _fixed_because(tree: exp.Expression, dates: tuple[DateInSql, ...], grain: Unit) -> str | None:
    for node in tree.find_all(exp.Extract):
        if node.name.lower() in UNITS or node.name.lower() == "doy":
            operand, parent = operand_of(node)
            values = [v for v in parent.iter_expressions() if v is not operand] if parent is not None else []
            if isinstance(parent, _COMPARISONS) and any(isinstance(v, exp.Literal) for v in values):
                return "Its query picks the period by number (a year or a month), not by date."
    for node in tree.find_all(exp.DateFromParts):
        if any(isinstance(part, exp.Literal) for part in node.iter_expressions()):
            return "Its query builds its dates from numbers."
    if not dates:
        return None  # nothing to move: it reads all data, or counts back from the newest day itself
    if any(d.whole_month for d in dates) and grain in ("day", "week"):
        return "Its query names months as text."
    names = [node.alias for node in tree.find_all(exp.Alias, exp.CTE)]
    names += [node.this for node in tree.find_all(exp.Literal) if node.is_string and date_of(node) is None]
    for name in names:
        words = _words(name)
        quarter = any(a == "q" and b in "1234" for a, b in zip(words, words[1:]))
        if quarter or any(_is_period_word(word) for word in words):
            return f'Its query names the period ("{name}"), and a name cannot move.'
    return None


def _words(text: str) -> list[str]:
    return [word.lower() for word in _WORDS.findall(text)]


def _is_period_word(word: str) -> bool:
    return word in _MONTH_NAMES or bool(re.fullmatch(r"(19|20)\d\d", word))


# -- moving ------------------------------------------------------------------------------------------


def plan_move(period: SqlPeriod, data_end: dt.date) -> Move:
    """How the period moves. data_end: the newest day of the data when the query was written."""
    unit, end = period.grain, period.end
    whole = _is_end(unit, data_end)
    if end is None or end >= data_end:
        return Move(data_end, unit, whole, reaches_data=True)
    if unit == "day":
        # Sales per branch of "the last three full months", asked in the middle of a month.
        for wider in UNITS[1:]:
            if _index(wider, end) == _complete(wider, data_end) and all(_fits(wider, d) for d in period.dates):
                return Move(data_end, wider, True, reaches_data=True)
        return Move(data_end, unit, whole, reaches_data=False)
    return Move(data_end, unit, True, reaches_data=_index(unit, end) == _complete(unit, data_end))


def moved_span(period: SqlPeriod, move: Move, data_end: dt.date) -> tuple[dt.date | None, dt.date]:
    """The first and the last day the query reads, for data up to `data_end`. None: from the beginning."""
    dates = [DateInSql(move.day(d, data_end), d.role, d.exclusive, d.whole_month) for d in period.dates]
    moved = SqlPeriod(tuple(dates), period.grain)
    return moved.start, min(moved.end or data_end, data_end)


def move_sql(sql: str, dialect: str, move: Move, data_end: dt.date) -> str:
    """The query with every date moved; the SQL as it is when nothing moves."""
    tree = sqlglot.parse_one(sql, read=dialect)
    changed = False
    for literal in list(tree.find_all(exp.Literal)):
        date = date_of(literal)
        if date is None:
            continue
        day = move.day(date, data_end)
        if day == date.day:
            continue
        old = literal.this.strip()
        literal.replace(exp.Literal.string(f"{day:%Y-%m}" if date.whole_month else day.isoformat() + old[10:]))
        changed = True
    return tree.sql(dialect=dialect, pretty=True) if changed else sql


# -- the calendar --------------------------------------------------------------------------------------


def _index(unit: Unit, day: dt.date) -> int:
    """The number of the unit a day is in; the next unit has the next number."""
    if unit == "day":
        return day.toordinal()
    if unit == "week":
        return (day.toordinal() - 1) // 7  # weeks start on Monday, like date_trunc('week')
    if unit == "month":
        return day.year * 12 + day.month - 1
    return day.year * 4 + (day.month - 1) // 3 if unit == "quarter" else day.year


def _complete(unit: Unit, day: dt.date) -> int:
    """The number of the last unit that is over at the end of `day`."""
    return _index(unit, day + dt.timedelta(days=1)) - 1


def _is_end(unit: Unit, day: dt.date) -> bool:
    return _index(unit, day) == _complete(unit, day)


def _fits(unit: Unit, date: DateInSql) -> bool:
    if date.role == "end":
        return _is_end(unit, date.last_day)
    return _is_end(unit, date.day - dt.timedelta(days=1))


def _add(unit: Unit, day: dt.date, steps: int) -> dt.date:
    if unit in ("day", "week"):
        return day + dt.timedelta(days=steps * (7 if unit == "week" else 1))
    months = day.year * 12 + day.month - 1 + steps * {"month": 1, "quarter": 3, "year": 12}[unit]
    first = dt.date(months // 12, months % 12 + 1, 1)
    last = _month_end(first)
    return last if day == _month_end(day) else first.replace(day=min(day.day, last.day))


def _month_end(day: dt.date) -> dt.date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])
