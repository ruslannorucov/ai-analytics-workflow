"""Verify the Olist e-commerce demo: data, relationships and access rules.

Usage (from the backend/ folder, after load_olist.py):
    python modules/demos/scripts/verify_olist.py

Checks, as the admin role:
- every raw table has the expected number of rows, and the foreign keys exist
- only the expected roles have privileges on its schemas
Checks, as analytics_reader (the role AI agents use):
- every analytics view can be read; a sample delivery query works
- the raw tables are NOT readable and nothing can be written
Checks, as app_writer:
- the demo data is NOT readable

Prints one line per check. Exit code 0 only if every check passes.
"""

import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from db_common import connect, describe  # noqa: E402
from olist_tables import OLIST_TABLES  # noqa: E402
from verify_database import check_grantees, expect_denied, report, run_checks  # noqa: E402


def check_admin() -> None:
    print(f"\n-- admin ({describe('DATABASE_ADMIN_URL')})")
    with connect("DATABASE_ADMIN_URL", autocommit=True) as conn:
        for table, _, expected in OLIST_TABLES:
            count = conn.execute(f"SELECT count(*) FROM olist.{table}").fetchone()[0]
            report(count == expected, f"olist.{table} rows", f"{count:,} (expected {expected:,})")

        fks = conn.execute(
            "SELECT count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
            "WHERE c.contype = 'f' AND n.nspname = 'olist'"
        ).fetchone()[0]
        report(fks == 6, "olist foreign keys", f"{fks} (expected 6)")

        check_grantees(conn, "olist", "analytics")


def check_reader() -> None:
    print(f"\n-- analytics_reader ({describe('ANALYTICS_DATABASE_URL')})")
    with connect("ANALYTICS_DATABASE_URL", autocommit=True) as conn:
        views = [r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.views WHERE table_schema = 'analytics' ORDER BY 1"
        )]
        report(len(views) == 9, "analytics views visible", ", ".join(views))
        for view in views:
            try:
                conn.execute(f"SELECT * FROM analytics.{view} LIMIT 1").fetchall()
                report(True, f"read analytics.{view}")
            except psycopg.Error as exc:
                report(False, f"read analytics.{view}", str(exc).splitlines()[0])

        search_path = conn.execute("SHOW search_path").fetchone()[0]
        report(search_path == "analytics", "default search_path", search_path)

        rows = conn.execute(
            """
            SELECT purchase_month, count(*) AS delivered,
                   round(100.0 * avg(is_late::int), 1) AS late_pct,
                   round(avg(delivery_days), 1) AS avg_days
            FROM order_delivery
            WHERE order_status = 'delivered' AND order_delivered_customer_date IS NOT NULL
              AND purchase_month BETWEEN '2018-03-01' AND '2018-05-01'
            GROUP BY purchase_month ORDER BY purchase_month
            """
        ).fetchall()
        report(len(rows) == 3, "sample query: late deliveries per month (Mar-May 2018)",
               "; ".join(f"{m:%Y-%m}: {n:,} delivered, {p}% late, {d} days avg" for m, n, p, d in rows))

        expect_denied(conn, "read raw table olist.orders", "SELECT * FROM olist.orders LIMIT 1")
        expect_denied(conn, "create table", "CREATE TABLE analytics.hack (id int)")
        expect_denied(conn, "delete through a view", "DELETE FROM analytics.orders")
        # Even if a session switches read-only off, privileges still refuse writes.
        expect_denied(conn, "write after disabling read-only",
                      "SET LOCAL transaction_read_only = off; DELETE FROM analytics.orders")
        expect_denied(conn, "create table after disabling read-only",
                      "SET LOCAL transaction_read_only = off; CREATE TABLE analytics.hack (id int)")


def check_writer() -> None:
    print(f"\n-- app_writer ({describe('APP_DATABASE_URL')})")
    with connect("APP_DATABASE_URL", autocommit=True) as conn:
        expect_denied(conn, "read company data analytics.orders", "SELECT * FROM analytics.orders LIMIT 1")
        expect_denied(conn, "read raw table olist.orders", "SELECT * FROM olist.orders LIMIT 1")


if __name__ == "__main__":
    sys.exit(run_checks(check_admin, check_reader, check_writer))
