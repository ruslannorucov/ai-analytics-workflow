"""The common Data Source interface.

Agents and analysis code depend only on this module, never on a specific
database. A new database type (Oracle, MySQL, ...) is added by writing one more
DataSource subclass; nothing above this layer changes.
"""

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from typing import Any

from app.cancellation import CancelToken, RunCancelledError

from .errors import DataSourceConfigError, DataSourceError, QueryRejectedError
from .sql_guard import GuardedQuery, HiddenColumns, SqlGuard

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    data_type: str
    description: str | None = None


@dataclass(frozen=True)
class TableInfo:
    """A table or view the agents are allowed to query."""

    name: str
    kind: str  # "view" or "table"
    description: str | None
    columns: tuple[ColumnInfo, ...]
    hidden_columns: tuple[str, ...] = ()  # personal data: they exist, but no query can read them


@dataclass(frozen=True)
class SchemaInfo:
    """What the agents can see: approved tables/views with their documentation."""

    database_type: str
    schema: str
    tables: tuple[TableInfo, ...]

    @property
    def table_names(self) -> list[str]:
        return [table.name for table in self.tables]

    def to_prompt(self) -> str:
        """Render the schema as compact text for an LLM prompt."""
        lines = [f"Database: {self.database_type}. Schema: {self.schema}.", ""]
        for table in self.tables:
            lines.append(f"{self.schema}.{table.name} ({table.kind}): {table.description or ''}".rstrip(": "))
            for column in table.columns:
                note = f" -- {column.description}" if column.description else ""
                lines.append(f"  - {column.name} {column.data_type}{note}")
            if table.hidden_columns:
                lines.append(f"  - hidden, personal data, no query can use them: {', '.join(table.hidden_columns)}. "
                             "Answer the rest of a question that asks for them with the other columns (ids, amounts).")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"


@dataclass(frozen=True)
class QueryResult:
    """Rows returned by a guarded query, plus what is needed to explain them."""

    sql: str  # the exact SQL that ran (after the guard), not the original text
    columns: list[str]
    rows: list[tuple[Any, ...]] = field(repr=False)
    duration_ms: int
    row_limit: int
    hit_row_limit: bool  # True when the result was cut at row_limit; more rows may exist

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def to_records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row)) for row in self.rows]


class DataSource(ABC):
    """Read-only access to one analytical database.

    The public methods are the whole contract:
    - get_schema(): approved tables/views and their descriptions
    - validate_query(sql): check SQL without running it (for human approval)
    - execute_query(sql, cancel): validate, then run with row limit and timeout;
      a cancel token lets a person stop the query while it runs

    Subclasses implement the database-specific parts (_load_schema, _run).
    execute_query is not meant to be overridden: every query passes the guard.
    """

    #: Database type shown to the LLM and in logs, e.g. "PostgreSQL".
    database_type: str = "unknown"
    #: sqlglot dialect used to parse and print SQL, e.g. "postgres", "oracle".
    sql_dialect: str = ""
    #: Functions the guard refuses for this database (lowercase names).
    blocked_functions: frozenset[str] = frozenset()
    blocked_function_prefixes: tuple[str, ...] = ()
    #: False: refuse package.function() as a whole, for a database whose packages can do anything.
    functions_of_packages: bool = True
    #: Tables of the database itself that hold no data and may be read, e.g. Oracle's dual.
    free_tables: frozenset[str] = frozenset()
    #: How this database differs from the SQL in the rules of the SQL agent, for its prompt.
    sql_notes: str = ""
    #: The smallest query, to see whether the database answers.
    probe_sql: str = "SELECT 1 AS ok"

    def __init__(
        self,
        *,
        schema: str,
        allowed_tables: list[str] | None = None,
        max_rows: int = 1000,
        timeout_seconds: int = 30,
        personal_columns: list[str] | None = None,
    ):
        """personal_columns: "view.column", hidden from everything above this layer."""
        if max_rows < 1:
            raise ValueError("max_rows must be at least 1")
        if timeout_seconds < 1:
            raise ValueError("timeout_seconds must be at least 1")
        self.schema = schema
        self.max_rows = max_rows
        self.timeout_seconds = timeout_seconds
        self._configured_tables = [t.lower() for t in allowed_tables] if allowed_tables else None
        self._personal_columns = frozenset(name.lower() for name in personal_columns or ())
        self._schema_cache: SchemaInfo | None = None
        self._guard_cache: SqlGuard | None = None

    # -- public contract -----------------------------------------------------

    def get_schema(self, refresh: bool = False) -> SchemaInfo:
        """Approved tables/views with descriptions. Cached until refresh=True."""
        if self._schema_cache is None or refresh:
            tables = self._load_schema()
            if self._configured_tables is not None:
                tables = [t for t in tables if t.name.lower() in self._configured_tables]
            tables = self._without_personal_columns(tables)
            self._schema_cache = SchemaInfo(self.database_type, self.schema, tuple(tables))
            self._guard_cache = None
            logger.info("Loaded schema %s: %d approved tables/views", self.schema, len(tables))
        return self._schema_cache

    def validate_query(self, sql: str) -> GuardedQuery:
        """Run the SQL guard only. Raises QueryRejectedError when the query is not allowed."""
        try:
            return self._guard().check(sql)
        except QueryRejectedError as exc:
            logger.warning("Query rejected (%s): %s", exc.code, exc.message)
            raise

    def execute_query(self, sql: str, cancel: CancelToken | None = None) -> QueryResult:
        """Validate the SQL, then run it read-only with the row limit and timeout.

        cancel: the token of the run the query belongs to. Raises RunCancelledError when
        the run is stopped before or while the query runs.
        """
        cancel = cancel or CancelToken()
        cancel.check()
        guarded = self.validate_query(sql)
        started = time.perf_counter()
        try:
            columns, rows = self._run(guarded, cancel)
        except DataSourceError as exc:
            if cancel.requested:  # the driver reports an interrupted query as an error
                logger.info("Query stopped after %d ms", _elapsed_ms(started))
                raise RunCancelledError("The run was stopped.") from None
            logger.warning("Query failed after %d ms: %s", _elapsed_ms(started), exc)
            raise
        duration_ms = _elapsed_ms(started)
        result = QueryResult(
            sql=guarded.sql,
            columns=columns,
            rows=rows,
            duration_ms=duration_ms,
            row_limit=guarded.row_limit,
            hit_row_limit=guarded.limit_added_by_guard and len(rows) >= guarded.row_limit,
        )
        logger.info("Query returned %d rows in %d ms", result.row_count, duration_ms)
        return result

    def probe(self) -> None:
        """Raises DataSourceError when the database does not answer."""
        self.execute_query(self.probe_sql)

    def describe(self) -> str:
        """Which database this is, safe to log: never the password."""
        return self.database_type

    def too_many_rights(self) -> str | None:
        """What the user of this connection may do besides reading, for the person who sets it up; None: nothing."""
        return None

    def close(self) -> None:
        """Release connections. Safe to call more than once."""

    # -- database-specific parts ---------------------------------------------

    @abstractmethod
    def _load_schema(self) -> list[TableInfo]:
        """Read the tables/views in self.schema that this connection can SELECT."""

    @abstractmethod
    def _run(self, query: GuardedQuery, cancel: CancelToken) -> tuple[list[str], list[tuple[Any, ...]]]:
        """Run an already validated query read-only, with self.timeout_seconds.

        Wrap the call that runs the query in `with cancel.stopping(stop)`, where stop()
        makes the database stop it (called from another thread).

        Must raise QueryTimeoutError, QueryExecutionError or DataSourceConnectionError
        instead of driver-specific exceptions.
        """

    # -- helpers ---------------------------------------------------------------

    def _without_personal_columns(self, tables: list[TableInfo]) -> list[TableInfo]:
        """The approved tables without the hidden columns. A name that does not exist stops the data
        source: with a typing mistake in it, the real column would be open to everybody."""
        found, result = set(), []
        for table in tables:
            hidden = tuple(c.name for c in table.columns if f"{table.name}.{c.name}".lower() in self._personal_columns)
            found |= {f"{table.name}.{name}".lower() for name in hidden}
            visible = tuple(c for c in table.columns if c.name not in hidden)
            if visible:
                result.append(replace(table, columns=visible, hidden_columns=hidden))
        if missing := sorted(self._personal_columns - found):
            raise DataSourceConfigError(
                f"personal_columns names columns that do not exist in {self.schema}: {', '.join(missing)}. "
                "Correct the names, or remove those that the view no longer has.")
        return result

    def _guard(self) -> SqlGuard:
        if self._guard_cache is None:
            self._guard_cache = SqlGuard(
                dialect=self.sql_dialect,
                schema=self.schema,
                allowed_tables=self.get_schema().table_names,
                max_rows=self.max_rows,
                blocked_functions=self.blocked_functions,
                blocked_function_prefixes=self.blocked_function_prefixes,
                functions_of_packages=self.functions_of_packages,
                free_tables=self.free_tables,
                hidden_columns={table.name: HiddenColumns(tuple(c.name for c in table.columns), table.hidden_columns)
                                for table in self.get_schema().tables if table.hidden_columns},
            )
        return self._guard_cache

    def __enter__(self) -> "DataSource":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
