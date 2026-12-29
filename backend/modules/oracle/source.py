"""Oracle data source (Oracle Database 12.1 and later), with Oracle's own driver.

    oracle://collections_reader:password@db.example.internal:1521/SERVICE_NAME

The driver runs in its thin mode: Python only, no Oracle Client on the server. That mode cannot do two
things, and the error messages name them: Oracle's native network encryption (use TLS: ?protocol=tcps),
and passwords stored only in the format of Oracle 10g.

Every query runs in its own READ ONLY transaction, with a time limit on the driver's call, and the
transaction is always rolled back. Names: Oracle writes COLLECTIONS_VIEWS.LOANS where people write
collections_views.loans. Everything above this layer sees the lower case, and Oracle understands both.
"""

import datetime as dt
import logging
import time
from typing import Any

import oracledb
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.cancellation import CancelToken
from app.datasource.base import ColumnInfo, DataSource, TableInfo
from app.datasource.errors import (
    DataSourceConfigError,
    DataSourceConnectionError,
    DataSourceError,
    QueryExecutionError,
    QueryTimeoutError,
)
from app.datasource.sql_guard import GuardedQuery

logger = logging.getLogger(__name__)

DEFAULT_PORT = 1521
CONNECT_SECONDS = 10
# After a table was loaded with TRUNCATE or changed, Oracle refuses it to a READ ONLY transaction for a
# second or two (ORA-01466).
CHANGED_TABLE_TRIES = 5
PROGRAM = "ai-analytics-workflow"  # what a DBA sees in V$SESSION
URL_OPTIONS = {"sid", "protocol", "wallet_location", "wallet_password"}

# ALL_... shows what this user may read, and nothing else.
SCHEMA_QUERY = """
    SELECT c.table_name, CASE WHEN v.view_name IS NULL THEN 'table' ELSE 'view' END, t.comments,
           c.column_name, c.data_type, c.data_precision, c.data_scale, c.char_length, m.comments
    FROM all_tab_columns c
    LEFT JOIN all_views v ON v.owner = c.owner AND v.view_name = c.table_name
    LEFT JOIN all_tab_comments t ON t.owner = c.owner AND t.table_name = c.table_name
    LEFT JOIN all_col_comments m ON m.owner = c.owner AND m.table_name = c.table_name AND m.column_name = c.column_name
    WHERE c.owner = :owner
    ORDER BY c.table_name, c.column_id
"""
# What the user may do besides reading: rights on the whole system, on single tables (also through a
# role), and tables of its own.
RIGHTS_QUERY = """
    SELECT 'it has the right ' || privilege FROM session_privs
     WHERE privilege NOT IN ('CREATE SESSION', 'SET CONTAINER', 'ALTER SESSION')
    UNION ALL
    SELECT 'it may change ' || LOWER(owner || '.' || table_name) FROM user_tab_privs_recd
     WHERE privilege IN ('INSERT', 'UPDATE', 'DELETE', 'ALTER')
    UNION ALL
    SELECT 'it may change ' || LOWER(owner || '.' || table_name) FROM role_tab_privs
     WHERE privilege IN ('INSERT', 'UPDATE', 'DELETE', 'ALTER') AND role IN (SELECT role FROM session_roles)
    UNION ALL
    SELECT 'it owns the table ' || LOWER(table_name) FROM user_tables
    ORDER BY 1
"""

SQL_NOTES = """\
This is Oracle SQL. Where the rules show other SQL, write it the Oracle way:
- Periods: TRUNC(d, 'MM') for the month ('IW' week, 'Q' quarter, 'YYYY' year, no second part: the day).
  Never date_trunc, never ::date.
- Dates as DATE '2026-01-31', written out, never TO_CHAR(d) = '...'. The day after a period ends it:
  d >= DATE '2026-01-01' AND d < DATE '2026-04-01'. A year before: ADD_MONTHS(m.month, -12).
- There is no FILTER: SUM(CASE WHEN ... THEN amount END), COUNT(CASE WHEN ... THEN 1 END).
- No AS in front of the name of a table or a subquery (FROM x.loans l). GROUP BY repeats the expression,
  not its number or its alias. A SELECT without a table reads FROM dual.
- An empty text is NULL: never compare with ''. No true and false in conditions.\
"""


class OracleDataSource(DataSource):
    database_type = "Oracle"
    sql_dialect = "oracle"
    sql_notes = SQL_NOTES
    probe_sql = "SELECT 1 AS ok FROM dual"
    free_tables = frozenset({"dual"})
    # Packages (UTL_HTTP.REQUEST, DBMS_...) are refused as a whole, see functions_of_packages. These are the
    # functions and types without a package that reach the network, other data or the session.
    functions_of_packages = False
    blocked_function_prefixes = ("dbms_", "utl_", "xdb", "dburi", "httpuri", "sys_")
    blocked_functions = frozenset({
        "uritype", "xmltype", "bfilename", "userenv", "ora_invoking_user", "ora_dst_affected", "xmlquery", "xmltable",
    })

    def __init__(self, url: str, **options: Any):
        super().__init__(**options)
        parameters = _parameters(url)
        self._address = (f"{parameters['user']}@{parameters['host']}:{parameters['port']}/"
                         f"{parameters.get('service_name') or parameters.get('sid')}")
        # min=0: the first question connects, not the start of the server. A connection that waited for a
        # minute is tried before it is used, because a firewall may have closed it.
        self._pool = oracledb.create_pool(
            **parameters, min=0, max=7, increment=1, timeout=600, ping_interval=60,
            getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=30_000,
            tcp_connect_timeout=CONNECT_SECONDS, retry_count=0, expire_time=2, program=PROGRAM,
        )

    def describe(self) -> str:
        """User, host and service, safe to log (no password)."""
        return self._address

    def too_many_rights(self) -> str | None:
        found = [text for text, in self._read(RIGHTS_QUERY)]
        more = f", and {len(found) - 1} more" if len(found) > 1 else ""
        return found[0] + more if found else None

    def close(self) -> None:
        try:
            self._pool.close(force=True)
        except oracledb.Error:  # closed already
            pass

    def _load_schema(self) -> list[TableInfo]:
        tables: dict[str, dict[str, Any]] = {}
        for table, kind, table_text, column, *data_type, column_text in self._read(SCHEMA_QUERY, owner=self.schema.upper()):
            entry = tables.setdefault(table, {"kind": kind, "description": table_text, "columns": []})
            entry["columns"].append(ColumnInfo(_name(column), _type_name(*data_type), column_text))
        return [TableInfo(_name(name), entry["kind"], entry["description"], tuple(entry["columns"]))
                for name, entry in tables.items()]

    def _read(self, sql: str, **values: Any) -> list[tuple[Any, ...]]:
        """A question to Oracle's own catalog."""
        try:
            with self._pool.acquire() as connection, connection.cursor() as cursor:
                connection.call_timeout = self.timeout_seconds * 1000
                return cursor.execute(sql, values).fetchall()
        except oracledb.Error as exc:
            raise _translate(exc) from None

    def _run(self, query: GuardedQuery, cancel: CancelToken) -> tuple[list[str], list[tuple[Any, ...]]]:
        for attempt in range(1, CHANGED_TABLE_TRIES + 1):
            try:
                return self._run_once(query, cancel)
            except QueryExecutionError as exc:
                if "ORA-01466" not in str(exc) or attempt == CHANGED_TABLE_TRIES:
                    raise
            time.sleep(1)
            cancel.check()
        raise AssertionError("unreachable")  # the last try returns or raises

    def _run_once(self, query: GuardedQuery, cancel: CancelToken) -> tuple[list[str], list[tuple[Any, ...]]]:
        try:
            connection = self._pool.acquire()
        except oracledb.Error as exc:
            raise _translate(exc) from None
        healthy = False
        try:
            connection.call_timeout = self.timeout_seconds * 1000
            connection.current_schema = self.schema.upper()
            with connection.cursor() as cursor:
                cursor.arraysize = min(query.row_limit, 1000)
                cursor.execute("SET TRANSACTION READ ONLY")
                with cancel.stopping(connection.cancel):
                    cursor.execute(query.sql, fetch_lobs=False)
                    description = cursor.description
                    rows = cursor.fetchmany(query.row_limit)
            connection.rollback()
            healthy = not cancel.requested  # a late cancel must not hit the next user of this connection
        except oracledb.Error as exc:
            error = _translate(exc)
            healthy = isinstance(error, QueryExecutionError) and not cancel.requested
            raise error from None
        finally:
            self._give_back(connection, healthy)
        return [_name(column[0]) for column in description], _days_as_dates(description, rows)

    def _give_back(self, connection: oracledb.Connection, healthy: bool) -> None:
        """Into the pool; a connection that was interrupted is closed. The pool rolls back what was open."""
        try:
            self._pool.release(connection) if healthy else self._pool.drop(connection)
        except oracledb.Error as exc:
            logger.info("A connection to %s could not be returned: %s", self._address, _first_line(exc))


DATA_SOURCE_TYPES = {"oracle": OracleDataSource}


def _parameters(url: str) -> dict[str, Any]:
    try:
        parsed = make_url(url)
    except ArgumentError:
        raise DataSourceConfigError("The address of the Oracle database is not valid.") from None
    options = dict(parsed.query)
    if unknown := sorted(set(options) - URL_OPTIONS):
        raise DataSourceConfigError(f"Unknown option of an Oracle address: {', '.join(unknown)}. "
                                    f"There are: {', '.join(sorted(URL_OPTIONS))}.")
    if not (parsed.username and parsed.password and parsed.host and (parsed.database or options.get("sid"))):
        raise DataSourceConfigError("An Oracle address is oracle://user:password@host:1521/SERVICE_NAME "
                                    "(or ?sid=NAME in place of the service name).")
    return {"user": parsed.username, "password": str(parsed.password), "host": parsed.host,
            "port": parsed.port or DEFAULT_PORT, **({"service_name": parsed.database} if parsed.database else {}), **options}


def _name(name: str) -> str:
    """LOANS is what people call loans. A name in another case was given in quotes and stays as it is."""
    return name.lower() if name == name.upper() else name


def _type_name(data_type: str, precision: int | None, scale: int | None, length: int | None) -> str:
    if data_type == "NUMBER" and precision is not None:
        return f"number({precision},{scale})" if scale else f"number({precision})"
    if data_type in ("VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR") and length:
        return f"{data_type.lower()}({length})"
    return data_type.lower()


def _days_as_dates(description: list, rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """Oracle's DATE has a time. When a whole column is at midnight, it holds days, like DATE elsewhere."""
    days = [index for index, column in enumerate(description) if column[1] is oracledb.DB_TYPE_DATE
            and all(row[index] is None or row[index].time() == dt.time() for row in rows)]
    if not days:
        return rows
    return [tuple(value.date() if index in days and value is not None else value for index, value in enumerate(row))
            for row in rows]


def _translate(exc: oracledb.Error) -> DataSourceError:
    """The driver's errors as those of the Data Source Layer, with a short message without the password."""
    code = getattr(exc.args[0], "full_code", "") if exc.args else ""
    message = _first_line(exc)
    if code in ("DPY-4024", "ORA-01013", "ORA-03156"):
        return QueryTimeoutError("The query took too long and was cancelled by the timeout.")
    if code == "DPY-3001" or "DPY-3001" in str(exc) or "ORA-12660" in str(exc):
        return DataSourceConnectionError("Cannot connect to the database: it wants Oracle's native network encryption, "
                                         "which this driver does not have. Use TLS (?protocol=tcps).")
    if code == "DPY-3015":
        return DataSourceConnectionError("Cannot connect to the database: the password of the user is stored only in the "
                                         "format of Oracle 10g. Set the password again in the database.")
    if code in ("ORA-01017", "ORA-28000", "ORA-28001", "ORA-01045", "ORA-12514", "ORA-12505", "ORA-03113", "ORA-03114",
                "ORA-03135", "ORA-01033", "ORA-01034") or code.startswith(("DPY-4", "DPY-6", "DPY-3010", "ORA-125")):
        return DataSourceConnectionError(f"Cannot connect to the database: {message}")
    if code == "ORA-01031":
        return QueryExecutionError(f"Permission denied by the database: {message}")
    return QueryExecutionError(f"The database could not run the query: {message}")


def _first_line(exc: Exception) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:300]
