"""What the cards of a data source can be filtered by: its fields, and the dates of its views.

A bundled dataset says it in its template: its dimensions (branch, channel) and its event dates. For an
uploaded file every text column is a field, except those with masked personal data.

A field has one name for all data sources: with "branch" in the restaurant data and in an Excel
file, one filter acts on the cards of both.
"""

import calendar
import datetime as dt
from dataclasses import dataclass

from app.datasets import DatasetTemplate
from app.datasource import DataSource, SchemaInfo

from .filter_sql import DateColumn, View, Views
from .models import DateFilter

# "All dates" is no cut at the first and last day of the data: those are of one view, another may go beyond them.
ALL_DAYS = dt.date(1900, 1, 1), dt.date(2999, 12, 31)
MAX_VALUES = 200  # values listed for a field; a list that is longer is no help to choose from
_TEXT_TYPES = ("text", "character", "varchar", "char", "bpchar", "nvarchar", "string")


@dataclass(frozen=True)
class SourceField:
    name: str
    label: str
    columns: dict[str, str]  # view -> its column
    view: str  # where its values are read
    values: tuple[str, ...] = ()  # when the template lists them

    def values_sql(self, schema: str) -> str:
        column = self.columns[self.view]
        return (f"SELECT DISTINCT {column} AS value FROM {schema}.{self.view} WHERE {column} IS NOT NULL "
                f"ORDER BY 1 LIMIT {MAX_VALUES + 1}")


@dataclass(frozen=True)
class SourceFields:
    views: Views
    fields: dict[str, SourceField]

    def by_column(self, view: str, column: str) -> SourceField | None:
        return next((field for field in self.fields.values() if field.columns.get(view) == column), None)


def read_fields(template: DatasetTemplate, source: DataSource) -> SourceFields:
    schema = source.get_schema()
    texts = _text_columns(schema)
    dates: dict[str, list[DateColumn]] = {}
    for date in template.dates:
        dates.setdefault(date.view, []).append(DateColumn(date.column, date.also))
    views = {table.name.lower(): View(frozenset(c.name.lower() for c in table.columns), tuple(dates.get(table.name, ())))
             for table in schema.tables}
    fields: dict[str, SourceField] = {}
    if template.kind == "file":
        for view, columns in texts.items():
            for column in sorted(columns - {m.split(".", 1)[1] for m in template.masked_columns if m.startswith(f"{view}.")}):
                known = fields.get(column)
                fields[column] = SourceField(column, _label(column), {**(known.columns if known else {}), view: column},
                                             known.view if known else view)
    for dimension in template.dimensions:
        if dimension.column in texts.get(dimension.view, ()):  # a date has its own filter
            # The same column in other views holds the same thing: orders.branch and payments.branch.
            columns = {view: dimension.column for view, names in texts.items() if dimension.column in names}
            fields[dimension.name] = SourceField(dimension.name, _label(dimension.name), columns, dimension.view,
                                                 tuple(dimension.values))
    return SourceFields(views, fields)


def days_of(date: DateFilter, newest: dt.date | None) -> tuple[dt.date, dt.date] | None:
    """The first and the last day. None: a relative period, and it is not known how new the data is."""
    if not date.is_relative:
        return date.start, date.end
    if newest is None:
        return None
    if date.preset == "all_dates":
        return ALL_DAYS
    if date.last is not None:
        return _back(newest + dt.timedelta(days=1), date.last, date.unit), newest
    month = newest.replace(day=1)
    if date.preset == "this_month":
        return month, newest
    if date.preset == "this_year":
        return newest.replace(month=1, day=1), newest
    if date.preset == "last_month":
        end = month - dt.timedelta(days=1)
        return end.replace(day=1), end
    days = {"last_7_days": 7, "last_30_days": 30, "last_90_days": 90}[date.preset]
    return newest - dt.timedelta(days=days - 1), newest


def _back(day: dt.date, count: int, unit: str) -> dt.date:
    """The same day so many units earlier: one month before 31 March is 28 February."""
    if unit in ("day", "week"):
        return day - dt.timedelta(days=count * (7 if unit == "week" else 1))
    months = day.year * 12 + day.month - 1 - count * (12 if unit == "year" else 1)
    year, month = max(months // 12, 1), months % 12 + 1
    return dt.date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def unit_of(value: str, unit: str) -> tuple[dt.date, dt.date] | None:
    """The days behind a point of a chart: '2026-11-01' of a chart by month is all of November."""
    try:
        day = dt.date.fromisoformat(f"{value}-01" if len(value) == 7 else value[:10])
    except ValueError:
        return None
    if unit == "day" and len(value) == 7:
        unit = "month"
    if unit == "week":
        return day, day + dt.timedelta(days=6)
    return around(day, unit)


def around(day: dt.date, unit: str) -> tuple[dt.date, dt.date]:
    """The first and the last day of the week, month ... that a day is in."""
    if unit == "day":
        return day, day
    if unit == "week":
        monday = day - dt.timedelta(days=day.weekday())
        return monday, monday + dt.timedelta(days=6)
    months = {"quarter": 3, "year": 12}.get(unit, 1)
    day = day.replace(month=(day.month - 1) // months * months + 1, day=1)
    last = dt.date(day.year + (day.month + months - 2) // 12, (day.month + months - 2) % 12 + 1, 1)
    return day, last.replace(day=calendar.monthrange(last.year, last.month)[1])


def _text_columns(schema: SchemaInfo) -> dict[str, set[str]]:
    return {table.name.lower(): {c.name.lower() for c in table.columns if c.data_type.lower().startswith(_TEXT_TYPES)}
            for table in schema.tables}


def _label(name: str) -> str:
    text = name.replace("_", " ").strip()
    return text[:1].upper() + text[1:]
