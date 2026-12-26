"""The Oracle data source (modules/oracle). The first part needs no database.

The second part needs a throwaway Oracle, e.g. the free one in a container:

    docker run -d -p 1521:1521 -e ORACLE_PASSWORD=ci-only gvenzl/oracle-free:slim-faststart
    export ORACLE_ADMIN_URL=oracle://system:ci-only@localhost:1521/FREEPDB1

It creates and drops the users WF_TEST_VIEWS, WF_TEST_READER and WF_TEST_WRITER.
"""

import datetime as dt
import os
import threading
import time

import oracledb
import pytest

from app.cancellation import CancelToken, RunCancelledError
from app.config import load_settings
from app.dashboards.filter_sql import CannotFilterError, DateColumn, View, filter_by_dates, filter_by_values, trace_output
from app.dashboards.period import move_sql, plan_move, read_period
from app.datasets.check import Level, check_dataset
from app.datasets.model import DatasetTemplate
from app.datasource import (
    DataSourceConfigError,
    DataSourceConnectionError,
    DataSourceSettings,
    QueryExecutionError,
    QueryRejectedError,
    QueryTimeoutError,
    SqlGuard,
    create_data_source,
)

SCHEMA = "wf_test_views"
ADMIN_URL = os.environ.get("ORACLE_ADMIN_URL")
needs_oracle = pytest.mark.skipif(not ADMIN_URL, reason="ORACLE_ADMIN_URL is not set")


# -- without a database --------------------------------------------------------------------------------


def _source(url="oracle://reader:secret@db.example.internal/SALES", **options):
    return create_data_source(DataSourceSettings(url=url, schema=SCHEMA, **options))


def _guard(**options) -> SqlGuard:
    kind = type(_source())
    return SqlGuard(dialect="oracle", schema=SCHEMA, allowed_tables=["loans"], max_rows=1000,
                    blocked_functions=kind.blocked_functions, blocked_function_prefixes=kind.blocked_function_prefixes,
                    functions_of_packages=kind.functions_of_packages, free_tables=kind.free_tables, **options)


def test_an_oracle_address_gets_the_oracle_data_source():
    source = _source()
    assert source.database_type == "Oracle" and source.sql_dialect == "oracle"
    assert source.describe() == "reader@db.example.internal:1521/SALES"
    assert _source("oracle://reader:secret@db:1600/?sid=OLD").describe() == "reader@db:1600/OLD"


@pytest.mark.parametrize("url", [
    "oracle://reader@db/SALES", "oracle://reader:secret@db", "oracle://reader:secret@db/SALES?mode=sysdba",
])
def test_a_wrong_address_is_explained_without_the_password(url):
    with pytest.raises(DataSourceConfigError) as raised:
        _source(url)
    assert "secret" not in str(raised.value)


def test_a_connection_can_be_oracle():
    settings = load_settings(analytics_database_url="postgresql://a:b@h/db", app_database_url="postgresql://a:b@h/db",
                             connections={"collections": "oracle://reader:secret@db/SALES"})
    template = DatasetTemplate(id="c", name="C", description="x", domain="banking", schema=SCHEMA, connection="collections")
    assert create_data_source(settings.data_source_settings(template)).database_type == "Oracle"


@pytest.mark.parametrize("sql", [
    "SELECT utl_http.request('http://x') FROM dual",
    "SELECT sys.utl_inaddr.get_host_name('x') AS a FROM wf_test_views.loans",
    "SELECT httpuritype('http://x').getclob() FROM dual",
    "SELECT dbms_session.unique_session_id FROM dual",
    "SELECT some_sequence.nextval FROM dual",
    "SELECT a.b.c(1) FROM wf_test_views.loans",
    "SELECT sys_context('USERENV', 'SESSION_USER') FROM dual",
    "SELECT * FROM wf_test_views.loans@other_database",
    "SELECT * FROM all_users",
    "SELECT * FROM sys.dual",
    "SELECT * FROM TABLE(some_function(1))",
    "SELECT * FROM wf_test_views.loans FOR UPDATE",
    "WITH FUNCTION f RETURN NUMBER IS BEGIN RETURN 1; END; SELECT f FROM dual",
    "BEGIN NULL; END;",
    "CALL some_procedure()",
])
def test_the_guard_refuses(sql):
    with pytest.raises(QueryRejectedError):
        _guard().check(sql)


def test_the_guard_writes_oracle_sql():
    checked = _guard().check("SELECT TRUNC(l.day, 'MM') AS month, COUNT(*) AS n FROM wf_test_views.loans l "
                             "WHERE l.day >= DATE '2026-01-01' GROUP BY TRUNC(l.day, 'MM') ORDER BY 1")
    assert "FETCH FIRST 1000 ROWS ONLY" in checked.sql and "LIMIT" not in checked.sql
    assert _guard().check(checked.sql).sql == checked.sql  # it runs again every day on a dashboard
    assert _guard().check("SELECT DATE '2026-01-31' AS day FROM dual").tables == ()


def test_hidden_columns_with_reserved_names():
    from app.datasource.sql_guard import HiddenColumns

    guard = _guard(hidden_columns={"loans": HiddenColumns(("id", "comment"), ("phone",))})
    sql = guard.check("SELECT * FROM wf_test_views.loans l").sql
    assert '"COMMENT"' in sql and "phone" not in sql.lower()
    assert guard.check(sql).sql == sql
    with pytest.raises(QueryRejectedError, match="personal data"):
        guard.check("SELECT l.phone FROM wf_test_views.loans l")


MONTHS = _guard().check(
    "SELECT TRUNC(l.day, 'MM') AS month, SUM(l.amount) AS total FROM wf_test_views.loans l "
    "WHERE l.day >= DATE '2026-01-01' AND l.day < DATE '2026-04-01' GROUP BY TRUNC(l.day, 'MM') ORDER BY 1").sql
YEAR_BEFORE = _guard().check(
    "WITH m AS (SELECT TRUNC(day, 'MM') AS month, SUM(amount) AS total FROM wf_test_views.loans GROUP BY TRUNC(day, 'MM')) "
    "SELECT a.month, a.total, b.total AS before FROM m a LEFT JOIN m b ON b.month = ADD_MONTHS(a.month, -12) "
    "WHERE a.month >= DATE '2026-01-01' AND a.month < DATE '2026-04-01' ORDER BY 1").sql
VIEWS = {"loans": View(frozenset({"id", "day", "branch", "amount"}), (DateColumn("day"),))}


def test_dashboards_read_and_move_the_period():
    period = read_period(MONTHS, "oracle")
    assert (period.start, period.end, period.grain) == (dt.date(2026, 1, 1), dt.date(2026, 3, 31), "month")
    move = plan_move(period, dt.date(2026, 3, 31))
    moved = move_sql(MONTHS, "oracle", move, dt.date(2026, 4, 30))
    assert "TO_DATE('2026-02-01', 'YYYY-MM-DD')" in moved and "TO_DATE('2026-05-01', 'YYYY-MM-DD')" in moved
    assert "CAST('" not in moved  # its meaning would depend on a setting of the session


@pytest.mark.parametrize("cut, grain", [("IW", "week"), ("Q", "quarter"), ("YYYY", "year"), ("DD", "day")])
def test_dashboards_know_the_units_of_oracle(cut, grain):
    assert read_period(f"SELECT TRUNC(day, '{cut}') AS d FROM wf_test_views.loans GROUP BY TRUNC(day, '{cut}')", "oracle").grain == grain


@pytest.mark.parametrize("written, day", [
    ("TO_DATE('31.01.2026', 'DD.MM.YYYY')", dt.date(2026, 1, 31)), ("TO_DATE('2026-01-31', 'YYYY-MM-DD')", dt.date(2026, 1, 31)),
    ("TIMESTAMP '2026-01-31 00:00:00'", dt.date(2026, 1, 31)),
])
def test_dates_in_other_forms(written, day):
    assert read_period(f"SELECT 1 AS x FROM wf_test_views.loans WHERE day >= {written}", "oracle").start == day


def test_dashboards_filter_oracle_sql():
    filtered = filter_by_dates(MONTHS, "oracle", VIEWS, dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert "TO_DATE('2026-02-01', 'YYYY-MM-DD')" in filtered and "TO_DATE('2026-03-01', 'YYYY-MM-DD')" in filtered
    assert "2026-01-01" not in filtered and "CAST('" not in filtered
    assert "'North'" in filter_by_values(MONTHS, "oracle", VIEWS, {"loans": "branch"}, ["North"])
    assert trace_output(MONTHS, "oracle", VIEWS, "month").unit == "month"
    compared = filter_by_dates(YEAR_BEFORE, "oracle", VIEWS, dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert "compared" in compared and "ADD_MONTHS" in compared and "2026-01-01" not in compared
    with pytest.raises(CannotFilterError):
        filter_by_dates("SELECT COUNT(*) AS n FROM wf_test_views.loans WHERE day >= TRUNC(SYSDATE) - 30", "oracle", VIEWS,
                        dt.date(2026, 2, 1), dt.date(2026, 2, 28))


# -- with a database -----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def database():
    """The address of the server, with three users: the owner of the views, a reader, and one with too many rights."""
    from sqlalchemy.engine import make_url

    admin = make_url(ADMIN_URL)
    users = ("WF_TEST_READER", "WF_TEST_WRITER", "WF_TEST_VIEWS")
    with oracledb.connect(user=admin.username, password=admin.password, host=admin.host, port=admin.port or 1521,
                          service_name=admin.database) as connection, connection.cursor() as cursor:
        def drop():
            for user in users:
                cursor.execute(f"BEGIN EXECUTE IMMEDIATE 'DROP USER {user} CASCADE'; EXCEPTION WHEN OTHERS THEN "
                               "IF SQLCODE != -1918 THEN RAISE; END IF; END;")

        drop()
        for statement in (
            *(f'CREATE USER {user} IDENTIFIED BY "Test-Only-1" QUOTA UNLIMITED ON USERS' for user in users),
            "GRANT CREATE SESSION TO WF_TEST_READER",
            "GRANT CREATE SESSION TO WF_TEST_WRITER",
            """CREATE TABLE WF_TEST_VIEWS.LOANS_DATA (id NUMBER(10) PRIMARY KEY, day DATE, booked_at DATE, branch VARCHAR2(20),
               amount NUMBER(12,2), phone VARCHAR2(20), "COMMENT" CLOB)""",
            """INSERT INTO WF_TEST_VIEWS.LOANS_DATA SELECT level, DATE '2026-01-01' + MOD(level, 90),
               DATE '2026-01-01' + level / 24, CASE MOD(level, 2) WHEN 0 THEN 'North' ELSE 'Bakı' END, level + 0.25,
               '+994 50 123 45 67', 'Text ' || level FROM dual CONNECT BY level <= 1500""",
            "CREATE VIEW WF_TEST_VIEWS.LOANS AS SELECT * FROM WF_TEST_VIEWS.LOANS_DATA",
            "COMMENT ON TABLE WF_TEST_VIEWS.LOANS IS 'Loans of a test'",
            "COMMENT ON COLUMN WF_TEST_VIEWS.LOANS.AMOUNT IS 'Amount in AZN'",
            "GRANT SELECT ON WF_TEST_VIEWS.LOANS TO WF_TEST_READER",
            "GRANT SELECT, DELETE ON WF_TEST_VIEWS.LOANS_DATA TO WF_TEST_WRITER",
        ):
            cursor.execute(statement)
        connection.commit()
        yield f"{admin.host}:{admin.port or 1521}/{admin.database}"
        drop()


@pytest.fixture(scope="module")
def loans(database):
    with create_data_source(DataSourceSettings(url=f"oracle://WF_TEST_READER:Test-Only-1@{database}", schema=SCHEMA,
                                               personal_columns=["loans.phone"], timeout_seconds=3)) as source:
        yield source


@needs_oracle
def test_reads_the_approved_views_with_their_comments(loans):
    schema = loans.get_schema(refresh=True)
    assert schema.table_names == ["loans"]  # not the table behind it, which the user cannot read
    [view] = schema.tables
    assert view.kind == "view" and view.description == "Loans of a test" and view.hidden_columns == ("phone",)
    types = {column.name: (column.data_type, column.description) for column in view.columns}
    assert types["amount"] == ("number(12,2)", "Amount in AZN") and types["id"][0] == "number(10)"
    assert types["branch"][0] == "varchar2(20)" and types["day"][0] == "date" and "comment" in types


@needs_oracle
def test_results_look_like_those_of_other_databases(loans):
    loans.probe()
    result = loans.execute_query('SELECT id, day, booked_at, branch, amount, "COMMENT" FROM wf_test_views.loans ORDER BY id')
    assert result.columns == ["id", "day", "booked_at", "branch", "amount", "comment"]
    assert result.rows[0] == (1, dt.date(2026, 1, 2), dt.datetime(2026, 1, 1, 1), "Bakı", 1.25, "Text 1")
    assert result.row_count == 1000 and result.hit_row_limit
    assert loans.execute_query("SELECT * FROM loans").columns == ["id", "day", "booked_at", "branch", "amount", "comment"]
    assert loans.execute_query("SELECT COUNT(*) AS n, MAX(day) AS last FROM loans WHERE branch = 'yox'").rows == [(0, None)]


@needs_oracle
@pytest.mark.parametrize("sql, months", [(MONTHS, 3), (YEAR_BEFORE, 3)])
def test_the_sql_of_dashboards_runs(loans, sql, months):
    assert loans.execute_query(sql).row_count == months
    february = filter_by_dates(sql, "oracle", VIEWS, dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert [row[0] for row in loans.execute_query(february).rows] == [dt.date(2026, 2, 1)]
    moved = move_sql(sql, "oracle", plan_move(read_period(sql, "oracle"), dt.date(2026, 3, 31)), dt.date(2026, 4, 30))
    assert loans.execute_query(moved).rows[0][0] == dt.date(2026, 2, 1)


@needs_oracle
def test_errors_of_the_database(loans):
    with pytest.raises(QueryExecutionError, match="ORA-00904"):
        loans.execute_query("SELECT nothing FROM wf_test_views.loans")
    with pytest.raises(QueryExecutionError, match="ORA-01476"):
        loans.execute_query("SELECT 1 / 0 AS x FROM dual")
    assert loans.execute_query("SELECT 1 AS x FROM dual").rows == [(1,)]


SLOW = ("SELECT COUNT(*) AS n FROM wf_test_views.loans a CROSS JOIN wf_test_views.loans b CROSS JOIN wf_test_views.loans c "
        "CROSS JOIN wf_test_views.loans d WHERE a.amount + b.amount + c.amount + d.amount < 0")


@needs_oracle
def test_a_slow_query_ends_at_the_timeout(loans):
    started = time.perf_counter()
    with pytest.raises(QueryTimeoutError):
        loans.execute_query(SLOW)
    assert time.perf_counter() - started < 10
    assert loans.execute_query("SELECT 1 AS x FROM dual").rows == [(1,)]


@needs_oracle
def test_a_person_stops_a_query(loans):
    cancel = CancelToken()
    threading.Timer(0.5, lambda: (cancel.request(), cancel.interrupt())).start()
    started = time.perf_counter()
    with pytest.raises(RunCancelledError):
        loans.execute_query(SLOW, cancel)
    assert time.perf_counter() - started < 2.5
    assert loans.execute_query("SELECT 1 AS x FROM dual").rows == [(1,)]


@needs_oracle
def test_the_reader_and_the_transaction_cannot_write(database, loans):
    assert loans.too_many_rights() is None
    writer = create_data_source(DataSourceSettings(url=f"oracle://WF_TEST_WRITER:Test-Only-1@{database}", schema=SCHEMA))
    with writer:
        assert writer.too_many_rights() == "it may change wf_test_views.loans_data"
        with writer._pool.acquire() as connection, connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            with pytest.raises(oracledb.DatabaseError, match="ORA-01456"):
                cursor.execute("DELETE FROM wf_test_views.loans_data")
    with create_data_source(DataSourceSettings(url=ADMIN_URL, schema=SCHEMA)) as admin:
        assert "it has the right" in admin.too_many_rights()


@needs_oracle
def test_the_check_of_a_template(database, loans):
    template = DatasetTemplate(
        id="loans", name="Loans", description="x", domain="banking", schema=SCHEMA,
        coverage={"view": "loans", "column": "day"},
        metrics=[{"name": "total", "description": "x", "view": "loans", "expression": "SUM(amount)"},
                 {"name": "wrong", "description": "x", "view": "loans", "expression": "SUM(nothing)"}])
    failed = [found.text for found in check_dataset(template, loans) if found.level is Level.FAIL]
    assert len(failed) == 1 and "metric wrong" in failed[0]


@needs_oracle
@pytest.mark.parametrize("user, address, message", [
    ("WF_TEST_READER:wrong", None, "ORA-01017"), ("WF_TEST_READER:Test-Only-1", "localhost:1/X", "Cannot connect"),
    ("WF_TEST_READER:Test-Only-1", "service", "Cannot connect"),
])
def test_a_connection_that_does_not_work(database, user, address, message):
    address = f"{database.split('/')[0]}/NOT_THERE" if address == "service" else address or database
    with create_data_source(DataSourceSettings(url=f"oracle://{user}@{address}", schema=SCHEMA)) as source:
        with pytest.raises(DataSourceConnectionError, match=message) as raised:
            source.get_schema()
        assert "Test-Only-1" not in str(raised.value)
