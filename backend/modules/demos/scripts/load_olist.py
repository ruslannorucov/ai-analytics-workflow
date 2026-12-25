"""Load the Olist CSV files into the raw "olist" tables.

Usage (from the backend/ folder):
    python modules/demos/scripts/download_olist.py   # first, if data/raw is empty
    python scripts/setup_database.py   # first, creates the tables
    python modules/demos/scripts/load_olist.py

Uses PostgreSQL COPY, which streams each file to the server in one bulk
operation (much faster than row-by-row INSERTs). The whole load runs in one
transaction: existing rows are removed and the new ones inserted, so a failure
leaves the previous data untouched.

Connects with DATABASE_ADMIN_URL.
"""

import argparse
import csv
import sys
import time
from pathlib import Path

from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from db_common import connect, describe, load_env  # noqa: E402
from olist_tables import DEFAULT_DATA_DIR, OLIST_TABLES  # noqa: E402


def read_header(path: Path) -> list[str]:
    # utf-8-sig drops the byte order mark that one of the source files starts with.
    with path.open(encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f))


def table_columns(conn, table: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'olist' AND table_name = %s AND is_identity = 'NO'
        ORDER BY ordinal_position
        """,
        [table],
    ).fetchall()
    return [r[0] for r in rows]


def copy_file(conn, table: str, path: Path) -> int:
    header = read_header(path)
    expected = table_columns(conn, table)
    if sorted(header) != sorted(expected):
        raise ValueError(f"{path.name}: columns {header} do not match olist.{table} {expected}")

    # Columns are listed in the file's order, so the table's order does not matter.
    statement = sql.SQL("COPY olist.{} ({}) FROM STDIN WITH (FORMAT csv, HEADER true)").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, header))
    )
    with conn.cursor() as cur:
        with path.open("rb") as f, cur.copy(statement) as copy:
            while chunk := f.read(1024 * 1024):
                copy.write(chunk)
        return cur.rowcount


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    args = parser.parse_args()

    missing = [f for _, f, _ in OLIST_TABLES if not (args.data_dir / f).exists()]
    if missing:
        print(f"[FAIL] missing files in {args.data_dir}: {', '.join(missing)}")
        print("       Run modules/demos/scripts/download_olist.py first.")
        return 1

    print(f"Connecting as {describe('DATABASE_ADMIN_URL')}")
    started = time.perf_counter()
    with connect("DATABASE_ADMIN_URL") as conn:
        try:
            with conn.transaction():
                tables = sql.SQL(", ").join(sql.Identifier("olist", t) for t, _, _ in OLIST_TABLES)
                conn.execute(sql.SQL("TRUNCATE {} RESTART IDENTITY").format(tables))
                for table, filename, expected_rows in OLIST_TABLES:
                    t0 = time.perf_counter()
                    rows = copy_file(conn, table, args.data_dir / filename)
                    status = "[ OK ]" if rows == expected_rows else "[WARN]"
                    print(f"{status} olist.{table}: {rows:,} rows ({time.perf_counter() - t0:.1f}s)"
                          + ("" if rows == expected_rows else f", expected {expected_rows:,}"))
        except Exception as exc:
            print(f"[FAIL] load rolled back: {type(exc).__name__}: {str(exc).splitlines()[0]}")
            return 1
        # Refresh planner statistics so queries on the new data get good plans.
        conn.autocommit = True
        conn.execute("ANALYZE " + ", ".join(f"olist.{t}" for t, _, _ in OLIST_TABLES))
    print(f"Load complete in {time.perf_counter() - started:.1f}s.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
