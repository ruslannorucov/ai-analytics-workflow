"""Turn an uploaded file into a stored dataset: clean tables -> masked -> DuckDB file.

    prepared = prepare_upload("Sales 2026.xlsx", content)
    prepared.profile   # what the file holds (tables, columns, masked personal data)
    prepared.data      # the tables as a zlib-compressed DuckDB database file

DuckDB stores every sheet as a table in the schema `upload`, with the original
header as the column comment. At run time the file is opened read-only
(app/datasource/duckdb.py).
"""

import datetime as dt
import os
import tempfile
import zlib
from dataclasses import dataclass

import duckdb
import pandas as pd

from .pii import Masker
from .reader import Table, read_tables

SCHEMA = "upload"


@dataclass(frozen=True)
class PreparedUpload:
    profile: dict
    data: bytes


def prepare_upload(filename: str, content: bytes, masker: Masker | None = None) -> PreparedUpload:
    """Raises FileReadError (written for users) when the file cannot be read."""
    tables = read_tables(filename, content)
    masked = (masker or Masker()).mask_tables(tables)
    kinds = {(m.table, m.column): m.kind for m in masked}
    data = _duckdb_file(tables, kinds)
    return PreparedUpload(profile=_profile(tables, masked, kinds), data=data)


def unpack(data: bytes, directory: str) -> str:
    """Write a stored DuckDB file to `directory`; returns its path."""
    path = os.path.join(directory, "data.duckdb")
    with open(path, "wb") as file:
        file.write(zlib.decompress(data))
    return path


def _duckdb_file(tables: list[Table], kinds: dict[tuple[str, str], str]) -> bytes:
    with tempfile.TemporaryDirectory(prefix="upload-") as directory:
        path = os.path.join(directory, "data.duckdb")
        conn = duckdb.connect(path)
        try:
            conn.execute(f"CREATE SCHEMA {SCHEMA}")
            for table in tables:
                conn.register("frame", table.frame)
                conn.execute(f"CREATE TABLE {SCHEMA}.{table.name} AS SELECT * FROM frame")
                conn.unregister("frame")
                conn.execute(f"COMMENT ON TABLE {SCHEMA}.{table.name} IS {_quote(f'Sheet {table.sheet}')}")
                for column, header in table.headers.items():
                    note = f"Original header: {header}"
                    if (table.name, column) in kinds:
                        note += f". Masked personal data ({kinds[(table.name, column)]}): values are tokens"
                    conn.execute(f"COMMENT ON COLUMN {SCHEMA}.{table.name}.{column} IS {_quote(note)}")
            conn.execute("CHECKPOINT")
        finally:
            conn.close()
        with open(path, "rb") as file:
            return zlib.compress(file.read(), level=6)


def _profile(tables: list[Table], masked, kinds: dict[tuple[str, str], str]) -> dict:
    profile_tables = []
    for table in tables:
        columns = []
        for column, header in table.headers.items():
            series = table.frame[column]
            entry = {"name": column, "header": header, "type": _type_name(series),
                     "nulls": int(series.isna().sum()), "masked": kinds.get((table.name, column))}
            if entry["type"] == "date" and series.notna().any():
                entry["first"] = _iso(series.min())
                entry["last"] = _iso(series.max())
            columns.append(entry)
        profile_tables.append({"name": table.name, "sheet": table.sheet, "rows": len(table.frame),
                               "columns": columns})
    return {"tables": profile_tables, "masked": [m.as_dict() for m in masked], "date_column": _date_column(profile_tables)}


def _date_column(tables: list[dict]) -> dict | None:
    """The first date column of the largest table: the period the data covers."""
    for table in sorted(tables, key=lambda t: -t["rows"]):
        for column in table["columns"]:
            if column["type"] == "date" and column.get("first"):
                return {"table": table["name"], "column": column["name"]}
    return None


def _type_name(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "boolean"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "date"
    if pd.api.types.is_numeric_dtype(series):
        return "number"
    return "text"


def _iso(value) -> str:
    if isinstance(value, (pd.Timestamp, dt.datetime)):
        return value.date().isoformat() if value.time() == dt.time() else value.isoformat()
    return str(value)


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"
