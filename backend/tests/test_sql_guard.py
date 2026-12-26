"""Unit tests for the SQL guard. No database needed."""

import pytest

from app.datasource import QueryRejectedError, SqlGuard
from app.datasource.postgres import PostgresDataSource

ALLOWED = ["orders", "order_delivery", "customers"]


@pytest.fixture
def guard() -> SqlGuard:
    return SqlGuard(
        dialect="postgres",
        schema="analytics",
        allowed_tables=ALLOWED,
        max_rows=100,
        blocked_functions=PostgresDataSource.blocked_functions,
        blocked_function_prefixes=PostgresDataSource.blocked_function_prefixes,
    )


# -- allowed queries ---------------------------------------------------------

@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders",
        "select order_id from analytics.orders",
        "SELECT o.order_id, c.state FROM orders o JOIN customers c ON c.customer_id = o.customer_id",
        "WITH monthly AS (SELECT purchase_month, count(*) AS n FROM order_delivery GROUP BY 1) "
        "SELECT * FROM monthly ORDER BY purchase_month",
        "SELECT order_id FROM orders UNION ALL SELECT order_id FROM order_delivery",
        "SELECT purchase_month, avg(is_late::int), percentile_cont(0.5) WITHIN GROUP (ORDER BY delivery_days) "
        "FROM order_delivery GROUP BY 1",
        "SELECT count(*) FILTER (WHERE customer_state LIKE 'S%') FROM order_delivery",
        "SELECT * FROM orders WHERE order_id IN (SELECT order_id FROM order_delivery WHERE is_late)",
        "SELECT * FROM orders;  -- a trailing semicolon and comment are fine",
    ],
)
def test_allows_analytical_selects(guard, sql):
    guarded = guard.check(sql)
    assert guarded.sql.upper().startswith(("SELECT", "WITH"))
    assert set(guarded.tables) <= set(ALLOWED)


def test_reports_tables_read(guard):
    guarded = guard.check("SELECT * FROM orders o JOIN analytics.customers c USING (customer_id)")
    assert guarded.tables == ("customers", "orders")


# -- LIMIT ---------------------------------------------------------------------

def test_adds_limit_when_missing(guard):
    guarded = guard.check("SELECT * FROM orders")
    assert guarded.sql.endswith("LIMIT 100")
    assert guarded.row_limit == 100 and guarded.limit_added_by_guard


def test_keeps_smaller_limit(guard):
    guarded = guard.check("SELECT * FROM orders LIMIT 5")
    assert guarded.sql.endswith("LIMIT 5")
    assert guarded.row_limit == 5 and not guarded.limit_added_by_guard


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders LIMIT 100000",
        "SELECT * FROM orders LIMIT ALL",
        "SELECT * FROM orders FETCH FIRST 5000 ROWS ONLY",
    ],
)
def test_lowers_large_or_unbounded_limit(guard, sql):
    guarded = guard.check(sql)
    assert guarded.sql.endswith("LIMIT 100")
    assert guarded.limit_added_by_guard


def test_limit_applies_to_whole_union(guard):
    guarded = guard.check("SELECT order_id FROM orders UNION SELECT order_id FROM order_delivery")
    assert guarded.sql.endswith("LIMIT 100")


def test_keeps_offset(guard):
    assert "OFFSET 10" in guard.check("SELECT * FROM orders LIMIT 5000 OFFSET 10").sql


# -- rejected queries ----------------------------------------------------------

@pytest.mark.parametrize(
    "sql, code",
    [
        ("", "empty_query"),
        ("   ", "empty_query"),
        ("-- just a comment", "empty_query"),
        ("SELEC * FROM orders", "parse_error"),
        ("SELECT 1; SELECT 2", "multiple_statements"),
        ("SELECT * FROM orders; DROP TABLE orders", "multiple_statements"),
        ("DELETE FROM orders", "not_select"),
        ("UPDATE orders SET order_status = 'x'", "not_select"),
        ("INSERT INTO orders (order_id) VALUES ('x')", "not_select"),
        ("DROP VIEW orders", "not_select"),
        ("CREATE TABLE hack AS SELECT * FROM orders", "not_select"),
        ("TRUNCATE orders", "not_select"),
        ("GRANT SELECT ON orders TO public", "not_select"),
        ("SET statement_timeout = 0", "not_select"),
        ("SET ROLE postgres", "not_select"),
        ("COPY orders TO '/tmp/orders.csv'", "not_select"),
        ("VACUUM orders", "not_select"),
        ("EXPLAIN ANALYZE SELECT * FROM orders", "not_select"),
        ("WITH gone AS (DELETE FROM orders RETURNING *) SELECT * FROM gone", "forbidden_operation"),
        ("SELECT * INTO hack FROM orders", "forbidden_operation"),
        ("SELECT * FROM orders FOR UPDATE", "forbidden_operation"),
        ("SELECT pg_sleep(60)", "function_not_allowed"),
        ("SELECT * FROM orders WHERE pg_catalog.pg_sleep(1) IS NOT NULL", "function_not_allowed"),
        ("SELECT pg_read_file('/etc/passwd')", "function_not_allowed"),
        ("SELECT set_config('statement_timeout', '0', false)", "function_not_allowed"),
        ("SELECT query_to_xml('DELETE FROM orders', true, true, '')", "function_not_allowed"),
        ("SELECT dblink('host=evil', 'SELECT 1')", "function_not_allowed"),
        ("SELECT lo_import('/etc/passwd')", "function_not_allowed"),
        ("SELECT nextval('some_sequence')", "function_not_allowed"),
        ("SELECT * FROM olist.orders", "table_not_allowed"),
        ("SELECT * FROM app.runs", "table_not_allowed"),
        ("SELECT * FROM products", "table_not_allowed"),
        ("SELECT * FROM pg_catalog.pg_roles", "table_not_allowed"),
        ("SELECT * FROM pg_user", "table_not_allowed"),
        ("SELECT * FROM information_schema.tables", "table_not_allowed"),
        ("SELECT * FROM otherdb.analytics.orders", "table_not_allowed"),
        ("SELECT * FROM generate_series(1, 1000000000)", "table_not_allowed"),
        ("SELECT * FROM orders WHERE order_id IN (SELECT order_id FROM olist.order_items)", "table_not_allowed"),
        ("WITH x AS (SELECT * FROM olist.orders) SELECT * FROM x", "table_not_allowed"),
    ],
)
def test_rejects(guard, sql, code):
    with pytest.raises(QueryRejectedError) as info:
        guard.check(sql)
    assert info.value.code == code


@pytest.mark.parametrize("sql", [
    "WITH secret AS (SELECT * FROM secret) SELECT * FROM secret",
    "WITH a AS (SELECT * FROM secret), secret AS (SELECT 1 AS one) SELECT * FROM a",
    "SELECT * FROM secret, (WITH secret AS (SELECT 1 AS one) SELECT * FROM secret) AS s",
    'WITH "Secret" AS (SELECT 1 AS one) SELECT * FROM secret',
])
def test_a_with_query_does_not_open_a_table_of_the_same_name(guard, sql):
    with pytest.raises(QueryRejectedError, match="secret is not an approved"):
        guard.check(sql)


@pytest.mark.parametrize("sql", [
    "WITH a AS (SELECT 1 AS n), b AS (SELECT * FROM a) SELECT * FROM b JOIN a ON true",
    "WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 5) SELECT * FROM n",
    "WITH a AS (SELECT 1 AS n) SELECT * FROM orders WHERE EXISTS (SELECT 1 FROM A)",
    "WITH a AS (WITH b AS (SELECT 1 AS n) SELECT * FROM b) SELECT * FROM a UNION ALL SELECT * FROM a",
    "WITH o AS (SELECT 1 AS n) (SELECT * FROM o) UNION (SELECT * FROM o)",
])
def test_with_queries_are_found_where_they_count(guard, sql):
    guard.check(sql)


def test_rejection_lists_allowed_tables(guard):
    with pytest.raises(QueryRejectedError) as info:
        guard.check("SELECT * FROM olist.orders")
    assert "customers, order_delivery, orders" in info.value.message


def test_cte_name_cannot_hide_a_schema_table(guard):
    # "x" is a CTE, but analytics.x / olist.x are real tables and must be checked.
    with pytest.raises(QueryRejectedError):
        guard.check("WITH x AS (SELECT 1) SELECT * FROM olist.x")
