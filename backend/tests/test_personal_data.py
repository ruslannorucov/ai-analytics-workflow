"""Personal data in a database: hidden columns, and the warning about columns nobody marked."""

import pytest
import sqlglot
from fastapi.testclient import TestClient
from logins import cookie

from app.auth import Role
from app.config import load_settings
from app.datasets import DatasetCatalog
from app.datasets.catalog import data_source_settings_for, load_template, template_files
from app.datasource import ColumnInfo, DataSourceConfigError, DataSourceError, QueryRejectedError, SqlGuard, TableInfo
from app.datasource import create_data_source
from app.datasource.sql_guard import HiddenColumns
from app.main import create_app
from app.personal_data import PersonalDataCheck, suspicious_columns

NAME, PHONE = "Test Customer", "+994 00"  # how the values of the hidden columns start (migration 031)


@pytest.fixture
def guard():
    return SqlGuard(dialect="postgres", schema="b", allowed_tables=["customers", "loans", "branches"], max_rows=100,
                    hidden_columns={"customers": HiddenColumns(("id", "region", "user", "Odd Name"), ("phone",))})


@pytest.fixture(scope="module")
def bank(db_settings):
    template = load_template(template_files()["bank"])
    source = create_data_source(data_source_settings_for(
        template, db_settings.analytics_database_url.get_secret_value(), max_rows=100, timeout_seconds=30))
    try:
        source.execute_query("SELECT 1 FROM customers")
    except DataSourceError as exc:
        pytest.skip(f"the trial bank is not loaded: {exc}")
    yield source
    source.close()


# -- the SQL guard: without a database --------------------------------------------------------


def flat(sql):
    return sqlglot.parse_one(sql, read="postgres").sql("postgres")


VISIBLE = 'SELECT id, region, "user", "Odd Name" FROM'


@pytest.mark.parametrize(("sql", "expected"), [
    ("SELECT * FROM customers", f"SELECT * FROM ({VISIBLE} customers) AS customers LIMIT 100"),
    ("SELECT b.customers.region FROM b.customers", f"SELECT customers.region FROM ({VISIBLE} b.customers) AS customers LIMIT 100"),
    ("SELECT c.id FROM loans l JOIN customers c ON c.id = l.id",
     f"SELECT c.id FROM loans AS l JOIN ({VISIBLE} customers) AS c ON c.id = l.id LIMIT 100"),
    ("SELECT id FROM loans", "SELECT id FROM loans LIMIT 100"),
])
def test_a_view_is_read_without_its_hidden_columns(guard, sql, expected):
    assert flat(guard.check(sql).sql) == expected


@pytest.mark.parametrize("sql", [
    "SELECT * FROM customers", "SELECT * FROM customers c, customers d", "SELECT * FROM (customers c JOIN loans l ON true)",
    "WITH x AS (SELECT * FROM b.customers) SELECT * FROM x UNION SELECT * FROM customers",
])
def test_checked_sql_can_run_again_without_growing(guard, sql):
    once = guard.check(sql).sql
    assert guard.check(once).sql == once


@pytest.mark.parametrize("sql", [
    f"SELECT * FROM ({VISIBLE} customers WHERE region = 'x') AS c",
    f"SELECT * FROM ({VISIBLE} customers AS customers(id, a, region)) AS c",  # region would show another column
    f"SELECT * FROM ({VISIBLE} customers AS c) AS c",
    f"{VISIBLE} customers",
])
def test_what_only_looks_like_a_checked_view_is_checked(guard, sql):
    assert flat(guard.check(sql).sql).count(f"({VISIBLE} customers) AS") == 1


@pytest.mark.parametrize("sql", [
    "SELECT phone FROM customers", "SELECT c.PHONE FROM customers c JOIN loans l ON l.id = c.id",
    "SELECT count(*) FROM customers WHERE phone LIKE '%7'", "SELECT * FROM loans l JOIN customers c ON c.phone = l.phone",
])
def test_a_hidden_column_is_refused_with_the_reason(guard, sql):
    with pytest.raises(QueryRejectedError, match="customers.phone holds personal data") as refused:
        guard.check(sql)
    assert refused.value.code == "column_hidden"


def test_the_same_name_elsewhere_is_no_problem(guard):
    guard.check("SELECT b.phone FROM branches b JOIN customers c ON c.region = b.region")
    guard.check("SELECT region AS phone FROM customers ORDER BY phone")


def test_a_with_query_cannot_take_the_name_of_the_view(guard):
    with pytest.raises(QueryRejectedError, match="another name"):
        guard.check("WITH customers AS (SELECT * FROM customers) SELECT * FROM customers")


# -- on the trial bank: nothing gets a value out ------------------------------------------------


def test_the_agents_do_not_see_the_columns(bank):
    customers = next(table for table in bank.get_schema().tables if table.name == "customers")
    assert customers.hidden_columns == ("full_name", "phone")
    assert not {"full_name", "phone"} & {column.name for column in customers.columns}
    assert "hidden, personal data, no query can use them: full_name, phone" in bank.get_schema().to_prompt()


@pytest.mark.parametrize("sql", [
    "SELECT * FROM customers", "SELECT c FROM customers c", "SELECT c.* FROM trial_bank_views.customers c",
    "SELECT row_to_json(c)::text FROM customers c", "SELECT to_jsonb(customers)::text FROM customers",
    "SELECT string_agg(customers::text, ';') FROM customers", "SELECT (customers).phone FROM customers",
    "SELECT phone(c) FROM customers c", "SELECT x.* FROM loans l, LATERAL (SELECT * FROM customers) x",
    "SELECT * FROM (SELECT customer_id, segment, age_band, region, income_band, customer_since FROM customers "
    "AS customers(a, b, c, d, e, segment, customer_id, region)) x",
    "SELECT c.a, c.g, c.h FROM customers AS c(a, b, c, d, e, f, g, h)", "WITH x AS (TABLE customers) SELECT * FROM x",
    "SELECT * FROM loans NATURAL JOIN customers", "SELECT region FROM customers UNION SELECT phone FROM customers",
    "SELECT * FROM ONLY customers", 'SELECT * FROM "customers"', 'WITH "Customers" AS (SELECT 1) SELECT * FROM customers',
    "WITH customers AS (SELECT * FROM customers) SELECT * FROM customers",
    "SELECT x.* FROM customers x, (WITH customers AS (SELECT 1 AS one) SELECT * FROM customers) y", "SELECT 1 FROM customers c GROUP BY c.phone",
    "SELECT l.loan_id FROM loans l WHERE EXISTS (SELECT 1 FROM customers WHERE phone LIKE '%1')",
])
def test_no_query_gets_a_hidden_value(bank, sql):
    try:
        rows = str(bank.execute_query(sql).rows)
    except DataSourceError as exc:
        rows = str(exc)
    assert NAME not in rows and PHONE not in rows


def test_the_values_are_there_for_the_database_itself(bank, db_settings):
    """Or the tests above would pass for a view without the columns."""
    open_source = create_data_source(data_source_settings_for(
        load_template(template_files()["bank"]).model_copy(update={"personal_columns": []}),
        db_settings.analytics_database_url.get_secret_value(), max_rows=5, timeout_seconds=30))
    try:
        rows = str(open_source.execute_query("SELECT * FROM customers").rows)
    finally:
        open_source.close()
    assert NAME in rows and PHONE in rows


def test_a_typing_mistake_closes_the_data_source(db_settings):
    template = load_template(template_files()["bank"]).model_copy(update={"personal_columns": ["customers.fone"]})
    source = create_data_source(data_source_settings_for(
        template, db_settings.analytics_database_url.get_secret_value(), max_rows=5, timeout_seconds=30))
    try:
        with pytest.raises(DataSourceConfigError, match="customers.fone"):
            source.execute_query("SELECT * FROM customers")
    finally:
        source.close()


def test_a_template_cannot_use_what_it_hides():
    template = load_template(template_files()["bank"])
    for hidden in ("payments.paid_on", "customers.fone fone"):
        with pytest.raises(ValueError):
            type(template).model_validate({**template.model_dump(by_alias=True), "personal_columns": [hidden]})


# -- the warning ----------------------------------------------------------------------------------


class Rows:
    """A data source with one table of texts."""

    schema = "s"

    def __init__(self, **columns):
        self.columns = columns

    def execute_query(self, sql):
        return type("Result", (), {"columns": list(self.columns), "rows": list(zip(*self.columns.values()))})


def look(types, decided=(), **values):
    table = TableInfo("people", "view", None, tuple(ColumnInfo(name, kind) for name, kind in types.items()))
    return {(c.column, c.kind, c.found_in) for c in suspicious_columns(
        Rows(**{name: values.get(name, ["-"]) for name in types}), table, frozenset(decided))}


def test_columns_are_found_by_name_and_by_value():
    assert look({"full_name": "text", "mobile": "bigint", "fin": "character varying(7)", "region": "text"}) == {
        ("people.full_name", "name", "name"), ("people.mobile", "phone", "name"), ("people.fin", "id_document", "name")}
    assert look({"note": "text", "code": "text"}, note=["call +994 50 123 45 67"], code=["1234567890123456"]) == {
        ("people.note", "phone", "values")}


def test_what_is_no_person_and_what_is_decided_stays_quiet():
    assert look({"customer_since": "date", "customer_reached": "boolean", "name_length": "integer",
                 "product_name": "text", "customer_id": "text"}) == set()
    assert look({"full_name": "text"}, decided=["people.full_name"]) == set()


def test_the_installed_data_sources_are_all_decided(datasets):
    for found in PersonalDataCheck(datasets).result():
        assert (found.suspicious, found.error) == ([], None), found


def test_the_answer_for_owners(repository, bank):
    settings = load_settings(access_mode="private", datasets=["bank"], default_dataset="bank")
    with TestClient(create_app(settings)) as client:
        found = client.get("/datasets/personal-data", headers=cookie(client, Role.OWNER)).json()["items"]
        assert client.get("/datasets/personal-data", headers=cookie(client, Role.MEMBER)).status_code == 403
    assert found == [{"id": "bank", "name": "Trial bank", "hidden": ["customers.full_name", "customers.phone"],
                      "suspicious": [], "error": None}]


def test_a_source_that_cannot_be_checked_says_so(datasets):
    class Closed:
        def get_schema(self):
            raise DataSourceError("secret-host is down")

    template = datasets.get("ecommerce")
    [found] = PersonalDataCheck(DatasetCatalog([template], lambda _: Closed())).result()
    assert found.error and "secret-host" not in found.error
