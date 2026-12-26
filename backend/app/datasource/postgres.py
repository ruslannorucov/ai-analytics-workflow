"""PostgreSQL data source (Supabase, local PostgreSQL, any managed PostgreSQL).

Uses SQLAlchemy Core with the psycopg driver, not the Supabase SDK, so the same
code works for every PostgreSQL. Supabase is just a connection URL.

Every query runs in its own READ ONLY transaction with a per-query
statement_timeout and a fixed search_path. The transaction is always rolled back.
"""

import functools
import logging
from typing import Any

import psycopg
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, DBAPIError, SQLAlchemyError

from app.cancellation import CancelToken

from .base import ColumnInfo, DataSource, TableInfo
from .errors import (
    DataSourceConfigError,
    DataSourceConnectionError,
    QueryExecutionError,
    QueryTimeoutError,
)
from .sql_guard import GuardedQuery

logger = logging.getLogger(__name__)

CANCEL_TIMEOUT_SECONDS = 5.0  # for the separate connection that carries a cancel request

# Tables and views in the schema that this login may SELECT, with their COMMENTs.
# pg_catalog is readable by every role, and has_table_privilege hides the rest.
SCHEMA_QUERY = text(
    """
    SELECT c.relname                                AS table_name,
           CASE WHEN c.relkind IN ('v', 'm') THEN 'view' ELSE 'table' END AS kind,
           obj_description(c.oid, 'pg_class')       AS table_description,
           a.attname                                AS column_name,
           format_type(a.atttypid, a.atttypmod)     AS data_type,
           col_description(c.oid, a.attnum)         AS column_description
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE n.nspname = :schema
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND has_table_privilege(c.oid, 'SELECT')
    ORDER BY c.relname, a.attnum
    """
)


RIGHTS_QUERY = text("""
    SELECT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS superuser,
           count(*) AS writable, min(n.nspname || '.' || c.relname) AS example
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND n.nspname NOT LIKE 'pg\\_%' AND has_schema_privilege(n.oid, 'USAGE')
      AND has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
""")


class PostgresDataSource(DataSource):
    database_type = "PostgreSQL"
    sql_dialect = "postgres"
    # Server functions an analytical query never needs: sleeping, reading server
    # files, remote connections, changing settings, sequences, running SQL passed
    # as text (query_to_xml and friends).
    blocked_function_prefixes = ("pg_", "lo_", "dblink")
    blocked_functions = frozenset({
        "set_config", "current_setting", "nextval", "setval", "currval", "lastval",
        "txid_current", "query_to_xml", "query_to_xmlschema", "query_to_xml_and_xmlschema",
        "cursor_to_xml", "cursor_to_xmlschema", "table_to_xml", "table_to_xmlschema",
        "table_to_xml_and_xmlschema", "schema_to_xml", "schema_to_xmlschema",
        "schema_to_xml_and_xmlschema", "database_to_xml", "database_to_xmlschema",
        "database_to_xml_and_xmlschema",
    })

    def __init__(self, url: str, **options: Any):
        super().__init__(**options)
        self._engine = create_engine(
            _psycopg_url(url),
            pool_pre_ping=True,  # replace connections the server or pooler closed
            pool_size=5,
            max_overflow=2,
            connect_args={"connect_timeout": 10, "application_name": "ai-analytics-workflow"},
        )

    def describe(self) -> str:
        """Host, database and user, safe to log (no password)."""
        url = self._engine.url
        return f"{url.username}@{url.host}:{url.port or 5432}/{url.database}"

    def too_many_rights(self) -> str | None:
        try:
            with self._engine.connect() as conn:
                row = conn.execute(RIGHTS_QUERY).one()
        except DBAPIError as exc:
            raise _translate(exc.orig, exc.connection_invalidated) from None
        if row.superuser:
            return "it is a superuser"
        if row.writable:
            more = f" and {row.writable - 1} more" if row.writable > 1 else ""
            return f"it may change {row.example}{more}"
        return None

    def close(self) -> None:
        self._engine.dispose()

    def _load_schema(self) -> list[TableInfo]:
        try:
            with self._engine.connect() as conn:
                rows = conn.execute(SCHEMA_QUERY, {"schema": self.schema}).all()
        except DBAPIError as exc:
            raise _translate(exc.orig, exc.connection_invalidated) from None
        tables: dict[str, dict[str, Any]] = {}
        for table_name, kind, table_desc, column_name, data_type, column_desc in rows:
            entry = tables.setdefault(table_name, {"kind": kind, "description": table_desc, "columns": []})
            entry["columns"].append(ColumnInfo(column_name, data_type, column_desc))
        return [
            TableInfo(name, entry["kind"], entry["description"], tuple(entry["columns"]))
            for name, entry in tables.items()
        ]

    def _run(self, query: GuardedQuery, cancel: CancelToken) -> tuple[list[str], list[tuple[Any, ...]]]:
        try:
            with self._engine.connect() as conn:
                transaction = conn.begin()
                try:
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                    # set_config(..., true) is SET LOCAL: it ends with this transaction.
                    conn.execute(
                        text("SELECT set_config('statement_timeout', :timeout, true), "
                             "set_config('search_path', :schema, true)"),
                        {"timeout": f"{self.timeout_seconds}s", "schema": self.schema},
                    )
                    # Run on the driver cursor without parameters: psycopg then sends the
                    # text unchanged, so a "%" in LIKE '%x%' is not read as a placeholder.
                    driver = conn.connection.driver_connection
                    # A cancel request goes to the server over a second connection and stops
                    # what this one runs, like Ctrl+C in psql.
                    stop = functools.partial(driver.cancel_safe, timeout=CANCEL_TIMEOUT_SECONDS)
                    with driver.cursor() as cursor, cancel.stopping(stop):
                        cursor.execute(query.sql)
                        columns = [column.name for column in cursor.description or []]
                        rows = [tuple(row) for row in cursor.fetchmany(query.row_limit)]
                finally:
                    transaction.rollback()
                    if cancel.requested:  # a late cancel must not hit the next user of this connection
                        conn.invalidate()
        except DBAPIError as exc:
            raise _translate(exc.orig, exc.connection_invalidated) from None
        except psycopg.Error as exc:
            raise _translate(exc) from None
        except SQLAlchemyError as exc:
            raise QueryExecutionError(f"Database error: {type(exc).__name__}") from None
        return columns, rows


def _psycopg_url(url: str) -> URL:
    """Accept postgresql:// and postgres:// URLs and always use the psycopg 3 driver."""
    try:
        parsed = make_url(url)
    except ArgumentError:
        raise DataSourceConfigError("The analytics database URL is not a valid connection URL.") from None
    return parsed.set(drivername="postgresql+psycopg")


def _translate(original: BaseException, connection_invalidated: bool = False) -> Exception:
    """Map driver errors to Data Source errors with a short, password-free message."""
    message = (str(original).strip().splitlines() or [type(original).__name__])[0]
    if isinstance(original, psycopg.errors.QueryCanceled):
        return QueryTimeoutError("The query took too long and was cancelled by the timeout.")
    if connection_invalidated or _is_connection_failure(original):
        return DataSourceConnectionError(f"Cannot connect to the database: {message}")
    if isinstance(original, psycopg.errors.InsufficientPrivilege):
        return QueryExecutionError(f"Permission denied by the database: {message}")
    return QueryExecutionError(f"The database could not run the query: {message}")


def _is_connection_failure(error: BaseException) -> bool:
    """Network failures and refused logins (SQLSTATE class 08 or 28, or none at all)."""
    if not isinstance(error, psycopg.OperationalError):
        return False
    sqlstate = getattr(error, "sqlstate", None)
    return sqlstate is None or sqlstate.startswith(("08", "28"))
