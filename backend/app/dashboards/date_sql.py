"""Reading and writing SQL with dates, for every database the platform knows.

The filters and the daily refresh look for dates in the SQL of a chart (period.py, filter_sql.py). They
know one form of a date, a text with a cast to DATE. Oracle has others, and TO_DATE('31.01.2026',
'DD.MM.YYYY') is the same day; so its dates are brought into that form here, and written as TO_DATE again.
"""

import datetime as dt

import sqlglot
from sqlglot import exp

#: A date moved by a period: month - INTERVAL '1 year', and Oracle's ADD_MONTHS(month, -12).
SHIFTS = (exp.Add, exp.Sub, exp.AddMonths)


def parse(sql: str, dialect: str) -> exp.Expression:
    """Raises SqlglotError when the SQL cannot be read."""
    tree = sqlglot.parse_one(sql, read=dialect)
    return tree.transform(_plain, copy=False) if dialect == "oracle" else tree


def write(tree: exp.Expression, dialect: str) -> str:
    if dialect == "oracle":  # there CAST('2026-01-31' AS DATE) depends on a setting of the session
        tree = tree.transform(_to_date)
    return tree.sql(dialect=dialect, pretty=True)


def unit_of(cut: exp.TimestampTrunc | exp.DateTrunc) -> str:
    """The unit of date_trunc('month', d) or TRUNC(d, 'MM'). Empty for a week that does not start on Monday."""
    unit = cut.args.get("unit")
    if isinstance(unit, exp.WeekStart):
        return "week" if unit.name.upper() == "MONDAY" else ""
    return cut.text("unit").lower()


def _plain(node: exp.Expression) -> exp.Expression:
    if isinstance(node, exp.DateStrToDate) and isinstance(node.this, exp.Literal):
        return exp.cast(node.this, "date")
    if isinstance(node, (exp.StrToDate, exp.StrToTime)) and isinstance(node.this, exp.Literal):
        try:
            moment = dt.datetime.strptime(node.this.name, node.text("format"))
        except ValueError:
            return node
        midnight = moment.time() == dt.time()
        return exp.cast(exp.Literal.string(moment.date().isoformat()), "date") if midnight else node
    if isinstance(node, exp.ToChar) and "YYYY" in node.text("format").upper():
        return exp.TimeToStr(this=node.this, format=exp.Literal.string(_strftime(node.text("format"))))
    if isinstance(node, exp.Anonymous) and node.name.upper() == "TRUNC" and len(node.expressions) == 1:
        return exp.Date(this=node.expressions[0])
    return node


def _to_date(node: exp.Expression) -> exp.Expression:
    if isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal) and node.this.is_string and node.is_type("date"):
        return exp.DateStrToDate(this=node.this)
    if isinstance(node, exp.Date) and not node.expressions:
        return exp.Anonymous(this="TRUNC", expressions=[node.this])
    return node


def _strftime(text: str) -> str:
    for ours, theirs in (("YYYY", "%Y"), ("MM", "%m"), ("DD", "%d")):
        text = text.replace(ours, theirs).replace(ours.lower(), theirs)
    return text
