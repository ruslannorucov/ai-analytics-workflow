"""Verify the restaurant demo (M1): data, planted issues and access rules.

Usage (from the backend/ folder, after load_restaurant.py):
    python scripts/verify_restaurant.py

Checks, as the admin role:
- every table has exactly the rows the generator makes for the loaded days
  (the generator is deterministic, so the expected counts are recomputed here)
- the planted data quality issues are there, so the Data Quality Agent has something to find
- the size of the demo, against Supabase's 500 MB free quota
Checks, as analytics_reader (the role AI agents use):
- every restaurant_analytics view can be read; a sample sales query works
- the raw "restaurant" tables are NOT readable and nothing can be written

Prints one line per check. Exit code 0 only if every check passes.
"""

import sys

import psycopg

import restaurant_demo as demo
from db_common import connect, describe, load_env
from verify_database import expect_denied, report, results

VIEWS = ["branches", "customers", "daily_branch_sales", "labor_daily", "menu_items", "menu_price_history",
         "order_lines", "orders", "payments", "reservations", "staff"]


def check_admin() -> None:
    print(f"\n-- admin ({describe('DATABASE_ADMIN_URL')})")
    with connect("DATABASE_ADMIN_URL", autocommit=True) as conn:
        first, last = conn.execute("SELECT min(shift_date), max(shift_date) FROM restaurant.shifts").fetchone()
        if first is None:
            report(False, "restaurant data loaded", "no data; run scripts/load_restaurant.py")
            return
        report(first == demo.START, "loaded days", f"{first} to {last}")
        expected = demo.generate(demo.START, last)
        for table in demo.MASTER_TABLES + demo.DAILY_TABLES:
            count = conn.execute(f"SELECT count(*) FROM restaurant.{table}").fetchone()[0]
            report(count == len(expected[table]), f"restaurant.{table} rows",
                   f"{count:,} (expected {len(expected[table]):,})")

        outages = [(day, branch) for day, branch in demo.OUTAGES if day <= last]
        for day, branch in outages:
            n = conn.execute("SELECT count(*) FROM restaurant.orders WHERE branch_id = %s AND opened_at::date = %s",
                             [branch, day]).fetchone()[0]
            report(n == 0, f"planted issue: POS outage, branch {branch} on {day}", f"{n} checks")
        issues = {
            "completed checks without closed_at":
                "SELECT count(*) FROM restaurant.orders WHERE status = 'completed' AND closed_at IS NULL",
            "negative quantities not marked as voided":
                "SELECT count(*) FROM restaurant.order_items WHERE quantity < 0 AND NOT voided",
            "payments recorded twice":
                "SELECT count(*) FROM (SELECT 1 FROM restaurant.payments GROUP BY order_id, method, amount, paid_at "
                "HAVING count(*) > 1) d",
            "menu items without unit_cost":
                "SELECT count(DISTINCT item_id) FROM restaurant.menu_price_history WHERE unit_cost IS NULL",
        }
        for name, query in issues.items():
            n = conn.execute(query).fetchone()[0]
            report(n > 0, f"planted issue: {name}", f"{n}")

        size = conn.execute(
            "SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'restaurant'"
        ).fetchone()[0]
        report(size < 150 * 1024**2, "size of the restaurant demo", f"{size / 1024**2:.0f} MB (limit 150 MB)")


def check_reader() -> None:
    print(f"\n-- analytics_reader ({describe('ANALYTICS_DATABASE_URL')})")
    with connect("ANALYTICS_DATABASE_URL", autocommit=True) as conn:
        views = [r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.views WHERE table_schema = 'restaurant_analytics' ORDER BY 1"
        )]
        report(views == VIEWS, "restaurant_analytics views visible", ", ".join(views))
        for view in views:
            try:
                conn.execute(f"SELECT * FROM restaurant_analytics.{view} LIMIT 1").fetchall()
                report(True, f"read restaurant_analytics.{view}")
            except psycopg.Error as exc:
                report(False, f"read restaurant_analytics.{view}", str(exc).splitlines()[0])

        rows = conn.execute(
            """
            SELECT branch, sum(net_sales) AS sales, round(avg(avg_check), 2) AS avg_check
            FROM restaurant_analytics.daily_branch_sales
            WHERE sales_date BETWEEN '2026-10-01' AND '2026-10-31'
            GROUP BY branch ORDER BY branch
            """
        ).fetchall()
        report(len(rows) == 3, "sample query: October 2026 sales per branch",
               "; ".join(f"{b}: {s:,.2f} AZN, avg check {c}" for b, s, c in rows))

        expect_denied(conn, "read raw table restaurant.orders", "SELECT * FROM restaurant.orders LIMIT 1")
        expect_denied(conn, "create table in restaurant_analytics", "CREATE TABLE restaurant_analytics.hack (id int)")
        # customers is a simple view (one table), so PostgreSQL would let it be written if privileges allowed.
        expect_denied(conn, "delete through a view", "DELETE FROM restaurant_analytics.customers")
        expect_denied(conn, "write after disabling read-only",
                      "SET LOCAL transaction_read_only = off; DELETE FROM restaurant_analytics.customers")


def main() -> int:
    load_env()
    for check in (check_admin, check_reader):
        try:
            check()
        except psycopg.Error as exc:  # no connection, or migrations 007/008 not applied
            report(False, f"{check.__name__}", f"{type(exc).__name__}: {str(exc).splitlines()[0]}")
    passed = sum(results)
    print(f"\n{passed}/{len(results)} checks passed.")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
