"""Integration tests: the Data Source Layer against a real PostgreSQL with the Phase 1 database.

Needs the database URLs (environment or backend/.env), ANALYTICS_DATABASE_URL
pointing to the analytics_reader role, and the Olist data loaded. Skipped when
not configured.
"""

import pytest

from app.cancellation import CancelToken
from app.config import ConfigError, load_settings
from app.datasource import (
    DataSourceConfigError,
    DataSourceConnectionError,
    DataSourceSettings,
    QueryExecutionError,
    QueryRejectedError,
    QueryTimeoutError,
    create_data_source,
)
from app.datasource.sql_guard import GuardedQuery

EXPECTED_VIEWS = {
    "customers", "order_delivery", "order_items", "order_payments", "order_reviews",
    "orders", "products", "sellers", "zip_code_locations",
}


@pytest.fixture(scope="module")
def settings() -> DataSourceSettings:
    try:
        return load_settings().data_source_settings("ecommerce")  # the Olist views these tests name
    except ConfigError:
        pytest.skip("database URLs are not configured")


@pytest.fixture(scope="module")
def source(settings):
    data_source = create_data_source(settings)
    try:
        data_source.get_schema()
    except DataSourceConnectionError as exc:
        pytest.skip(f"database not reachable: {exc}")
    yield data_source
    data_source.close()


# -- schema --------------------------------------------------------------------

def test_schema_lists_only_approved_views(source):
    schema = source.get_schema()
    assert set(schema.table_names) == EXPECTED_VIEWS
    assert all(table.kind == "view" for table in schema.tables)


def test_schema_carries_descriptions(source):
    delivery = next(t for t in source.get_schema().tables if t.name == "order_delivery")
    assert "delivery performance" in delivery.description
    is_late = next(c for c in delivery.columns if c.name == "is_late")
    assert is_late.data_type == "boolean"
    assert "promised date" in is_late.description


def test_schema_prompt_text(source):
    prompt = source.get_schema().to_prompt()
    assert prompt.startswith("Database: PostgreSQL. Schema: analytics.")
    assert "analytics.order_delivery (view):" in prompt
    assert "  - delay_days integer -- " in prompt


def test_allowlist_from_config_narrows_schema(settings):
    narrow = DataSourceSettings(url=settings.url, allowed_tables=["orders", "customers"])
    with create_data_source(narrow) as source:
        assert source.get_schema().table_names == ["customers", "orders"]
        with pytest.raises(QueryRejectedError) as info:
            source.execute_query("SELECT * FROM order_delivery")
        assert info.value.code == "table_not_allowed"


# -- queries -------------------------------------------------------------------

def test_runs_delivery_query(source):
    result = source.execute_query(
        """
        SELECT purchase_month, count(*) AS delivered, round(100.0 * avg(is_late::int), 1) AS late_pct
        FROM order_delivery
        WHERE order_status = 'delivered' AND order_delivered_customer_date IS NOT NULL
          AND purchase_month BETWEEN '2018-03-01' AND '2018-05-01'
        GROUP BY purchase_month ORDER BY purchase_month
        """
    )
    assert result.columns == ["purchase_month", "delivered", "late_pct"]
    assert result.row_count == 3
    assert not result.hit_row_limit
    march = result.to_records()[0]
    assert str(march["purchase_month"]) == "2018-03-01"
    assert march["late_pct"] > 15  # March 2018 was the worst month (about 19% late)


def test_percent_sign_in_like_is_not_a_placeholder(source):
    result = source.execute_query("SELECT count(*) AS n FROM customers WHERE city LIKE 'sao%'")
    assert result.rows[0][0] > 0


def test_row_limit_is_enforced(settings):
    small = DataSourceSettings(url=settings.url, max_rows=25)
    with create_data_source(small) as source:
        result = source.execute_query("SELECT order_id FROM orders")
        assert result.row_count == 25 and result.hit_row_limit
        assert result.sql.endswith("LIMIT 25")
        result = source.execute_query("SELECT order_id FROM orders LIMIT 3")
        assert result.row_count == 3 and not result.hit_row_limit


def test_timeout_cancels_slow_query(settings):
    quick = DataSourceSettings(url=settings.url, timeout_seconds=1)
    with create_data_source(quick) as source:
        with pytest.raises(QueryTimeoutError):
            source.execute_query("SELECT count(*) FROM order_items a CROSS JOIN order_items b")


def test_database_errors_are_wrapped(source):
    with pytest.raises(QueryExecutionError, match='column "no_such_column" does not exist'):
        source.execute_query("SELECT no_such_column FROM orders")
    # The connection is still usable after an error.
    assert source.execute_query("SELECT count(*) FROM sellers").rows[0][0] == 3095


def test_guard_rejects_before_database(source):
    with pytest.raises(QueryRejectedError):
        source.execute_query("SELECT * FROM olist.orders")


# -- defense in depth ------------------------------------------------------------

@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM analytics.orders",
        "SELECT * FROM olist.orders",
        "SELECT * FROM app.runs",
        "CREATE TABLE analytics.hack (id int)",
    ],
)
def test_database_role_refuses_even_if_guard_is_bypassed(source, sql):
    """Skip the guard on purpose: the read-only role must still refuse the statement."""
    unchecked = GuardedQuery(original_sql=sql, sql=sql, tables=(), row_limit=10, limit_added_by_guard=False)
    with pytest.raises(QueryExecutionError):
        source._run(unchecked, CancelToken())


# -- configuration and connection errors -------------------------------------------

def test_unsupported_database_type():
    with pytest.raises(DataSourceConfigError, match="'mysql' is not supported yet. Supported: .*postgresql"):
        create_data_source(DataSourceSettings(url="mysql://user:secret@host/db"))


def test_settings_repr_hides_url(settings):
    assert "url" not in repr(settings)


def test_wrong_password_error_hides_password(settings):
    from sqlalchemy.engine import make_url

    wrong = make_url(settings.url).set(password="WrongSecret123").render_as_string(hide_password=False)
    with create_data_source(DataSourceSettings(url=wrong)) as source:
        with pytest.raises(DataSourceConnectionError) as info:
            source.get_schema()
    assert "WrongSecret123" not in str(info.value)
