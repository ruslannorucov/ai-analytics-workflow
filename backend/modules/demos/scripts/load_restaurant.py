"""Load the restaurant demo data (M1) into the raw "restaurant" tables.

Usage (from the backend/ folder, after setup_database.py):
    python modules/demos/scripts/load_restaurant.py                  # full load: 2025-12-01 to 2026-11-30
    python modules/demos/scripts/load_restaurant.py --end 2026-12-19 # full load up to another day
    python modules/demos/scripts/load_restaurant.py --day 2026-12-20 # add or replace one day
    python modules/demos/scripts/load_restaurant.py --until 2026-12-20  # add every missing day up to this one

The data comes from modules/demos/scripts/restaurant_demo.py: synthetic, but deterministic, so
a day loaded on its own is identical to the same day in a full load. That is
what lets the demo receive "yesterday's sales" every morning (M1, PR 6).

A full load replaces everything in one transaction; --day and --until replace
only the days they load. A failure rolls back and leaves the previous data.
Connects with DATABASE_ADMIN_URL.
"""

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import restaurant_demo as demo  # noqa: E402
from db_common import connect, describe, load_env  # noqa: E402

# Parents before children (foreign keys).
LOAD_ORDER = demo.MASTER_TABLES + demo.DAILY_TABLES


def copy_rows(conn, table: str, rows: list[tuple]) -> int:
    columns = demo.TABLE_COLUMNS[table]
    statement = sql.SQL("COPY restaurant.{} ({}) FROM STDIN").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns))
    )
    with conn.cursor() as cur, cur.copy(statement) as copy:
        for row in rows:
            copy.write_row(row)
    return len(rows)


def delete_day(conn, day: dt.date) -> None:
    """Remove one business day's checks, payments, shifts and reservations."""
    day_orders = "SELECT order_id FROM restaurant.orders WHERE opened_at >= %(day)s AND opened_at < %(next)s"
    params = {"day": day, "next": day + dt.timedelta(days=1)}
    conn.execute(f"DELETE FROM restaurant.payments WHERE order_id IN ({day_orders})", params)
    conn.execute(f"DELETE FROM restaurant.order_items WHERE order_id IN ({day_orders})", params)
    conn.execute("DELETE FROM restaurant.orders WHERE opened_at >= %(day)s AND opened_at < %(next)s", params)
    conn.execute("DELETE FROM restaurant.shifts WHERE shift_date = %(day)s", params)
    conn.execute("DELETE FROM restaurant.reservations WHERE reserved_for >= %(day)s AND reserved_for < %(next)s",
                 params)


def load_days(conn, days: list[dt.date]) -> dict[str, int]:
    master = demo.build_master()
    counts = dict.fromkeys(demo.DAILY_TABLES, 0)
    for day in days:
        delete_day(conn, day)
        data = demo.generate_day(master, day)
        for table in demo.DAILY_TABLES:
            counts[table] += copy_rows(conn, table, data.rows[table])
    return counts


def full_load(conn, end: dt.date) -> None:
    rows = demo.generate(demo.START, end)
    tables = sql.SQL(", ").join(sql.Identifier("restaurant", t) for t in LOAD_ORDER)
    conn.execute(sql.SQL("TRUNCATE {}").format(tables))
    for table in LOAD_ORDER:
        t0 = time.perf_counter()
        count = copy_rows(conn, table, rows[table])
        print(f"[ OK ] restaurant.{table}: {count:,} rows ({time.perf_counter() - t0:.1f}s)")


def parse_day(text: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date (YYYY-MM-DD): {text!r}") from None


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--end", type=parse_day, default=demo.END, help="last day of a full load")
    mode.add_argument("--day", type=parse_day, help="add or replace this one day")
    mode.add_argument("--until", type=parse_day, help="add every day after the latest loaded day, up to this one")
    args = parser.parse_args()

    print(f"Connecting as {describe('DATABASE_ADMIN_URL')}")
    started = time.perf_counter()
    with connect("DATABASE_ADMIN_URL") as conn:
        try:
            with conn.transaction():
                if args.day or args.until:
                    loaded = conn.execute("SELECT count(*) FROM restaurant.branches").fetchone()[0]
                    if not loaded:
                        print("[FAIL] the restaurant demo is not loaded yet; run a full load first")
                        return 1
                    if args.day:
                        days = [args.day]
                    else:
                        latest = conn.execute("SELECT max(opened_at)::date FROM restaurant.orders").fetchone()[0]
                        latest = latest or demo.START - dt.timedelta(days=1)
                        days = list(demo.days(latest + dt.timedelta(days=1), args.until))
                    counts = load_days(conn, days)
                    span = f"{days[0]} to {days[-1]}" if len(days) > 1 else (str(days[0]) if days else "no new days")
                    print(f"[ OK ] {len(days)} day(s) loaded ({span}): "
                          + ", ".join(f"{t} {n:,}" for t, n in counts.items()))
                else:
                    full_load(conn, args.end)
        except Exception as exc:
            print(f"[FAIL] load rolled back: {type(exc).__name__}: {str(exc).splitlines()[0]}")
            return 1
        # Fresh planner statistics, so the views get good query plans.
        conn.autocommit = True
        conn.execute("ANALYZE " + ", ".join(f"restaurant.{t}" for t in LOAD_ORDER))
    print(f"Load complete in {time.perf_counter() - started:.1f}s.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
