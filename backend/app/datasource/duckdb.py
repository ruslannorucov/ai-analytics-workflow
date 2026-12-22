"""DuckDB data source: SQL over an uploaded file (M1 Excel Agent).

DuckDB is an analytical SQL engine that runs inside this process (no server),
over a database file. An uploaded Excel or CSV file is stored as such a file
(app/uploads/store.py); here it is opened for the agents, read-only.

The same contract as PostgreSQL (base.py): the agents, the SQL guard, the Data
Quality Agent and the Insight Agent do not know which engine answers.

Walls around the file, like the read-only role of PostgreSQL:
- the file is opened read_only: no INSERT, UPDATE, CREATE, ATTACH
- enable_external_access = false: no reading other files or URLs
  (read_csv('/etc/passwd') or httpfs), no extensions
- lock_configuration = true: a query cannot switch either back on
- the SQL guard allows one SELECT over the file's tables, with a LIMIT
- a timer interrupts a query that runs longer than the timeout
"""

import logging
import threading
from typing import Any

import duckdb

from app.cancellation import CancelToken

from .base import ColumnInfo, DataSource, TableInfo
from .errors import DataSourceConnectionError, QueryExecutionError, QueryTimeoutError
from .sql_guard import GuardedQuery

logger = logging.getLogger(__name__)


class DuckDbDataSource(DataSource):
    database_type = "DuckDB"
    sql_dialect = "duckdb"
    # File, network and settings functions: a question about the data never needs them.
    blocked_function_prefixes = ("read_", "parquet_", "duckdb_", "pragma_", "sniff_", "iceberg_", "delta_")
    blocked_functions = frozenset({
        "glob", "getenv", "current_setting", "query", "query_table", "sql_auto_complete", "which_secret",
        "load_extension", "install_extension", "set_config",
    })

    def __init__(self, path: str, **options: Any):
        super().__init__(**options)
        self.path = path
        self._lock = threading.Lock()  # one DuckDB connection; queries of parallel runs take turns
        try:
            self._conn = duckdb.connect(path, read_only=True, config={"enable_external_access": False})
            self._conn.execute(f"SET search_path = '{self.schema}'")
            self._conn.execute("SET lock_configuration = true")
        except duckdb.Error as exc:
            raise DataSourceConnectionError(f"The uploaded file could not be opened: {_first_line(exc)}") from None

    def describe(self) -> str:
        return f"duckdb:{self.schema}"

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except duckdb.Error:
                pass

    def _load_schema(self) -> list[TableInfo]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT t.table_name, t.comment, c.column_name, c.data_type, c.comment "
                "FROM duckdb_tables() t JOIN duckdb_columns() c "
                "  ON c.schema_name = t.schema_name AND c.table_name = t.table_name "
                "WHERE t.schema_name = ? ORDER BY t.table_name, c.column_index",
                [self.schema],
            ).fetchall()
        tables: dict[str, dict[str, Any]] = {}
        for table_name, table_comment, column_name, data_type, column_comment in rows:
            entry = tables.setdefault(table_name, {"description": table_comment, "columns": []})
            entry["columns"].append(ColumnInfo(column_name, data_type.lower(), column_comment))
        return [TableInfo(name, "table", entry["description"], tuple(entry["columns"]))
                for name, entry in tables.items()]

    def _run(self, query: GuardedQuery, cancel: CancelToken) -> tuple[list[str], list[tuple[Any, ...]]]:
        with self._lock:
            timed_out = threading.Event()

            def interrupt() -> None:
                timed_out.set()
                self._conn.interrupt()

            timer = threading.Timer(self.timeout_seconds, interrupt)
            timer.start()
            try:
                with cancel.stopping(self._conn.interrupt):
                    cursor = self._conn.execute(query.sql)
                    columns = [column[0] for column in cursor.description or []]
                    rows = [tuple(row) for row in cursor.fetchmany(query.row_limit)]
            except duckdb.InterruptException:
                raise QueryTimeoutError("The query took too long and was cancelled by the timeout.") from None
            except duckdb.Error as exc:
                if timed_out.is_set():
                    raise QueryTimeoutError("The query took too long and was cancelled by the timeout.") from None
                raise QueryExecutionError(f"DuckDB could not run the query: {_first_line(exc)}") from None
            finally:
                timer.cancel()
        return columns, rows


def _first_line(exc: Exception) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:300]
