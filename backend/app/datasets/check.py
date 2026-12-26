"""Does a template fit its database? For whoever writes one (scripts/check_data_sources.py).

Everything is asked through the Data Source Layer, so it is asked as the agents will ask: with the
read-only user, only the approved views, through the SQL guard.
"""

from collections.abc import Iterator
from enum import StrEnum
from typing import NamedTuple

from app.datasource import DataSource, DataSourceError

from .model import DatasetTemplate


class Level(StrEnum):
    OK = "OK"
    NOTE = "NOTE"  # works, and somebody should look at it
    FAIL = "FAIL"


class Finding(NamedTuple):
    level: Level
    text: str


def check_dataset(template: DatasetTemplate, source: DataSource) -> Iterator[Finding]:
    """What is right and wrong, in the order in which it is repaired: the connection first."""
    try:
        source.execute_query("SELECT 1 AS ok")
        schema = source.get_schema()
    except DataSourceError as exc:
        yield Finding(Level.FAIL, f"the views cannot be read: {exc}")
        return
    if not schema.tables:
        yield Finding(Level.FAIL, f"the user sees no view in the schema {template.schema_name}")
        return
    yield Finding(Level.OK, f"{source.describe()}: {len(schema.tables)} views in {template.schema_name}")
    try:
        rights = source.too_many_rights()
    except DataSourceError as exc:
        yield Finding(Level.NOTE, f"the rights of the user could not be checked: {exc}")
    else:
        if rights:
            yield Finding(Level.FAIL, f"the user of the connection is not read-only: {rights}")
        else:
            yield Finding(Level.OK, "the user of the connection can only read")
    undescribed = [table.name for table in schema.tables if not table.description]
    if undescribed:
        yield Finding(Level.NOTE, f"no comment on: {', '.join(undescribed)}. The agents understand a view by the "
                                  "comments of the view and of its columns")

    columns = {(table.name, column.name) for table in schema.tables for column in table.columns}
    missing = sorted(f"{what} names {view}.{column}" for what, view, column in _columns_used(template)
                     if (view, column) not in columns)
    views = {table.name for table in schema.tables}
    missing += [f"the template names the view {view}" for view in sorted(template.views_used() - views)]
    for text in missing:
        yield Finding(Level.FAIL, f"{text}, which the user cannot see")
    if not missing:
        yield Finding(Level.OK, "every view and column of the template exists")

    for name, sql in _queries(template):
        try:
            result = source.execute_query(sql)
        except DataSourceError as exc:
            yield Finding(Level.FAIL, f"{name}: {exc}")
            continue
        if not result.rows or all(value is None for value in result.rows[0]):
            yield Finding(Level.NOTE, f"{name}: runs, and finds nothing")
        else:
            yield Finding(Level.OK, f"{name}: runs in {result.duration_ms} ms")


def _columns_used(template: DatasetTemplate) -> Iterator[tuple[str, str, str]]:
    for dimension in template.dimensions:
        yield f"dimension {dimension.name}", dimension.view, dimension.column
    for date in template.dates:
        for column in (date.column, *date.also):
            yield "[[dates]]", date.view, column
    for relation in template.relationships:
        yield "[[relationships]]", relation.from_view, relation.from_column
        yield "[[relationships]]", relation.to_view, relation.to_column
    if template.coverage:
        yield "[coverage]", template.coverage.view, template.coverage.column


def _queries(template: DatasetTemplate) -> Iterator[tuple[str, str]]:
    if template.coverage:
        yield "coverage", template.coverage_sql()
    for metric in template.metrics:
        yield f"metric {metric.name}", template.metric_sql(metric)
    for query in template.verified_queries:
        yield f"verified query {query.question!r}", query.sql
    for check in template.quality_checks:
        yield f"quality check {check.name}", check.sql
