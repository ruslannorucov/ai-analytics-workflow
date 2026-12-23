"""Uploaded Excel and CSV files: reading, masking personal data and the DuckDB data source.

No database server needed: DuckDB runs in this process.
"""

import io
import time

import duckdb
import pandas as pd
import pytest

from app.datasource import QueryExecutionError, QueryRejectedError, QueryTimeoutError
from app.datasource.duckdb import DuckDbDataSource
from app.history.models import Upload
from app.uploads import FileReadError, Masker, prepare_upload, read_tables
from app.uploads.pii import column_kind, luhn
from app.uploads.reader import MAX_COLUMNS, sql_name
from app.uploads.store import SCHEMA, unpack
from app.uploads.template import template_for

KEY = b"test-key"


def xlsx(**sheets: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name.replace("_", " "), index=False)
    return buffer.getvalue()


SALES = pd.DataFrame({
    "Tarix": ["05.01.2026", "17.01.2026", "03.02.2026", "28.02.2026"],
    "Müştəri adı": ["Aysel Məmmədova", "Rauf Əliyev", "Aysel Məmmədova", "Nigar Həsənli"],
    "Email": ["aysel@example.com", "rauf@example.com", "aysel@example.com", None],
    "Customer ID": ["C001", "C002", "C001", "C003"],
    "Product name": ["Tea", "Coffee", "Cake", "Tea"],
    "Net Sales (AZN)": ["12,50", "1 234,00", "7,25", "3,00"],
    "Note": ["call +994 50 123 45 67", "card 4111 1111 1111 1111", "ok", "order 1234567890123"],
})
BRANCHES = pd.DataFrame({"Branch": ["Nizami", "28 May"], "City": ["Baku", "Baku"], "Opened": [2019, 2021]})


@pytest.fixture(scope="module")
def prepared():
    return prepare_upload("Sales 2026.xlsx", xlsx(Sales=SALES, Branches=BRANCHES), Masker(KEY))


@pytest.fixture
def source(prepared, tmp_path):
    with DuckDbDataSource(unpack(prepared.data, str(tmp_path)), schema=SCHEMA, max_rows=100,
                          timeout_seconds=2) as data_source:
        yield data_source


# -- reading files ---------------------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("Müştəri adı", "musteri_adi"), ("Net Sales (AZN)", "net_sales_azn"), ("2024", "column_2024"),
    ("Date", "date_column"), ("  ", "column"), ("Şəhər / Region", "seher_region"),
])
def test_headers_become_sql_names(text, expected):
    assert sql_name(text) == expected


def test_excel_sheets_become_tables_with_types():
    tables = read_tables("Sales 2026.xlsx", xlsx(Sales=SALES, Branches=BRANCHES, Empty=pd.DataFrame()))
    assert [(t.name, t.sheet) for t in tables] == [("sales", "Sales"), ("branches", "Branches")]  # empty sheet left out
    sales = tables[0]
    assert list(sales.frame.columns) == ["tarix", "musteri_adi", "email", "customer_id", "product_name",
                                         "net_sales_azn", "note"]
    assert sales.headers["net_sales_azn"] == "Net Sales (AZN)"
    assert sales.frame["net_sales_azn"].tolist() == [12.5, 1234.0, 7.25, 3.0]  # decimal comma, space thousands
    assert sales.frame["tarix"].dt.strftime("%Y-%m-%d").tolist()[:2] == ["2026-01-05", "2026-01-17"]  # day first
    assert sales.frame["customer_id"].tolist()[0] == "C001"


def test_csv_separator_encoding_and_number_styles():
    content = "Sifariş No;Məbləğ;Tarix;Kod\n1;1.234,50;2026-03-01;007\n2;99,90;2026-03-02;010\n".encode("utf-8-sig")
    [table] = read_tables("orders.csv", content)
    assert table.name == "orders" and table.sheet == "orders"
    assert table.frame["mebleg"].tolist() == [1234.5, 99.9]
    assert table.frame["kod"].tolist() == ["007", "010"]  # codes with leading zeros stay text
    us = read_tables("us.csv", b"amount,day\n\"1,234.50\",12/31/2026\n\"2,000.00\",01/15/2026\n")[0]
    assert us.frame["amount"].tolist() == [1234.5, 2000.0]
    assert us.frame["day_column"].dt.strftime("%Y-%m-%d").tolist() == ["2026-12-31", "2026-01-15"]
    windows = read_tables("old.csv", "Name,Price\nCafé,3\n".encode("cp1252"))[0]
    assert windows.frame["name"].tolist() == ["Café"]


@pytest.mark.parametrize("filename, content, message", [
    ("report.pdf", b"%PDF", ".pdf is not supported"),
    ("broken.xlsx", b"not a zip file", "could not be read"),
    ("empty.csv", b"", "could not be read"),
    ("blank.xlsx", xlsx(Sheet1=pd.DataFrame()), "every sheet is empty"),
    ("wide.csv", (",".join(f"c{i}" for i in range(MAX_COLUMNS + 1)) + "\n" + ",".join("1" * (MAX_COLUMNS + 1))).encode(),
     "columns; the limit is"),
])
def test_files_that_cannot_be_read_get_a_message_for_users(filename, content, message):
    with pytest.raises(FileReadError, match=message):
        read_tables(filename, content)


# -- personal data ---------------------------------------------------------------------


@pytest.mark.parametrize("column, kind", [
    ("email", "email"), ("musteri_adi", "name"), ("customer", "name"), ("telefon", "phone"), ("iban", "iban"),
    ("fin_kod", "id_document"), ("address", "address"), ("customer_id", None), ("product_name", None),
    ("customer_segment", None), ("net_sales_azn", None), ("branch_name", None),
])
def test_personal_columns_are_found_by_name(column, kind):
    assert column_kind(column) == kind


def test_luhn():
    assert luhn("4111111111111111") and not luhn("1234567890123")


def test_personal_data_is_masked_before_storage(prepared, source):
    masked = {(m["table"], m["column"]): m for m in prepared.profile["masked"]}
    assert set(masked) == {("sales", "musteri_adi"), ("sales", "email"), ("sales", "note")}
    assert masked[("sales", "email")]["how"] == "column" and masked[("sales", "email")]["values"] == 3
    assert masked[("sales", "note")]["how"] == "values" and masked[("sales", "note")]["values"] == 2

    rows = source.execute_query("SELECT musteri_adi, email, customer_id, note FROM sales").to_records()
    names = [r["musteri_adi"] for r in rows]
    assert names[0] == names[2] != names[1] and names[0].startswith("name_")  # same person, same token
    assert rows[3]["email"] is None  # empty stays empty
    assert rows[0]["customer_id"] == "C001"  # codes are already pseudonyms
    assert rows[0]["note"].startswith("call phone_") and rows[1]["note"].startswith("card card_")
    assert rows[3]["note"] == "order 1234567890123"  # not a card number (Luhn)
    stored = zlib_text(prepared.data)
    for secret in ("Aysel", "aysel@example.com", "123 45 67", "4111"):
        assert secret not in stored


def test_tokens_cannot_be_linked_across_uploads():
    one, two = Masker(b"a"), Masker(b"b")
    assert one.token("email", "x@y.az") == one.token("email", "x@y.az") != two.token("email", "x@y.az")
    assert Masker().token("email", "x@y.az") != Masker().token("email", "x@y.az")  # random key per upload


def zlib_text(data: bytes) -> str:
    import zlib

    return zlib.decompress(data).decode("latin-1")


# -- the stored file and its profile ------------------------------------------------------


def test_profile_describes_tables_columns_and_dates(prepared):
    profile = prepared.profile
    assert [(t["name"], t["sheet"], t["rows"]) for t in profile["tables"]] == [("sales", "Sales", 4),
                                                                              ("branches", "Branches", 2)]
    columns = {c["name"]: c for c in profile["tables"][0]["columns"]}
    assert columns["tarix"]["type"] == "date" and columns["tarix"]["first"] == "2026-01-05"
    assert columns["tarix"]["last"] == "2026-02-28"
    assert columns["net_sales_azn"]["type"] == "number" and columns["email"]["nulls"] == 1
    assert columns["email"]["masked"] == "email" and columns["tarix"]["masked"] is None
    assert profile["date_column"] == {"table": "sales", "column": "tarix"}


def test_dataset_template_of_an_upload(prepared):
    upload = Upload(id="file_0123456789ab", name="Sales 2026", filename="Sales 2026.xlsx", size_bytes=1000,
                    profile=prepared.profile, data_bytes=len(prepared.data), created_at=pd.Timestamp.now(tz="UTC"))
    template = template_for(upload)
    assert template.kind == "file" and template.schema_name == SCHEMA and template.id == upload.id
    assert "sales (4 rows)" in template.description and "masked" in " ".join(template.instructions).lower()
    assert (template.coverage.view, template.coverage.column) == ("sales", "tarix")
    assert ("sales", "tarix") in [(date.view, date.column) for date in template.dates]
    assert template.masked_columns and all(name.startswith("sales.") for name in template.masked_columns)


# -- DuckDB data source ---------------------------------------------------------------------


def test_schema_has_the_original_headers(source):
    schema = source.get_schema()
    assert schema.table_names == ["branches", "sales"]
    sales = next(t for t in schema.tables if t.name == "sales")
    comments = {c.name: c.description for c in sales.columns}
    assert comments["net_sales_azn"].startswith("Original header: Net Sales (AZN)")
    assert "Masked personal data (email)" in comments["email"]
    assert sales.description == "Sheet Sales"


def test_sql_over_the_file_with_the_row_limit(source):
    result = source.execute_query(
        "SELECT date_trunc('month', tarix) AS month, sum(net_sales_azn) AS sales FROM sales GROUP BY 1 ORDER BY 1")
    assert [(str(r["month"])[:10], r["sales"]) for r in result.to_records()] == [("2026-01-01", 1246.5),
                                                                              ("2026-02-01", 10.25)]
    assert "LIMIT 100" in result.sql


@pytest.mark.parametrize("sql, code", [
    ("SELECT * FROM read_csv('/etc/passwd')", None),
    ("SELECT getenv('HOME')", None),
    ("SELECT * FROM duckdb_settings()", None),
    ("COPY sales TO '/tmp/out.csv'", None),
    ("SELECT * FROM pg_catalog.pg_tables", None),
    ("ATTACH '/tmp/other.db'", None),
])
def test_the_guard_refuses_files_settings_and_other_tables(source, sql, code):
    with pytest.raises(QueryRejectedError):
        source.execute_query(sql)


def test_the_file_is_read_only_without_external_access_even_past_the_guard(source):
    conn = source._conn  # what a query that slipped past the guard would meet
    for statement in ("CREATE TABLE upload.hack (id int)", "DELETE FROM upload.sales",
                      "SELECT * FROM read_csv('/etc/passwd')", "SET enable_external_access = true",
                      "INSTALL httpfs"):
        with pytest.raises(duckdb.Error):
            conn.execute(statement)


def test_errors_and_timeouts_become_data_source_errors(prepared, tmp_path):
    with pytest.raises(QueryExecutionError):
        with DuckDbDataSource(unpack(prepared.data, str(tmp_path)), schema=SCHEMA) as source:
            source.execute_query("SELECT no_such_column FROM sales")
    big = tmp_path / "big"
    big.mkdir()
    rows = pd.DataFrame({"x": range(3000)})
    data = prepare_upload("big.csv", rows.to_csv(index=False).encode()).data
    with DuckDbDataSource(unpack(data, str(big)), schema=SCHEMA, timeout_seconds=1) as source:
        started = time.perf_counter()
        with pytest.raises(QueryTimeoutError):
            source.execute_query("SELECT sum(a.x * b.x * c.x) FROM big a, big b, big c")
        assert time.perf_counter() - started < 10
