"""Verify the trial bank: data, planted issues and access rules.

Usage (from the backend/ folder, after load_bank.py):
    python modules/trial_bank/scripts/verify_bank.py

Checks, as the admin role:
- every table has exactly the rows the generator makes for the loaded day
- the planted data quality issues are there, so the Data Quality Agent has something to find
- the money of the views agrees with the raw tables
- only the expected roles have privileges on its schemas
Checks, as analytics_reader (the role AI agents use):
- every view can be read; the raw tables cannot, and nothing can be written

Prints one line per check. Exit code 0 only if every check passes.
"""

import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import bank_data  # noqa: E402
from db_common import connect, describe  # noqa: E402
from verify_database import check_grantees, expect_denied, report, run_checks  # noqa: E402

VIEWS = ["branches", "collectors", "contacts", "customers", "installments", "loans", "payments", "portfolio",
         "promises"]


def check_admin() -> None:
    print(f"\n-- admin ({describe('DATABASE_ADMIN_URL')})")
    with connect("DATABASE_ADMIN_URL", autocommit=True) as conn:
        until = conn.execute("SELECT max(until) FROM trial_bank.loaded").fetchone()[0]
        if until is None:
            report(False, "trial bank loaded", "no data; run modules/trial_bank/scripts/load_bank.py")
            return
        report(True, "trial bank loaded", f"{bank_data.START} to {until}")
        expected = bank_data.generate(until)
        for table in bank_data.TABLES:
            count = conn.execute(f"SELECT count(*) FROM trial_bank.{table}").fetchone()[0]
            report(count == len(expected[table]), f"trial_bank.{table} rows",
                   f"{count:,} (expected {len(expected[table]):,})")

        issues = {
            "payments recorded twice":
                "SELECT count(*) FROM (SELECT 1 FROM trial_bank.payments GROUP BY loan_id, paid_at, amount "
                "HAVING count(*) > 1) d",
            "contacts without a result": "SELECT count(*) FROM trial_bank.contacts WHERE result IS NULL",
            "customers without an income band": "SELECT count(*) FROM trial_bank.customers WHERE income_band IS NULL",
        }
        for name, query in issues.items():
            found = conn.execute(query).fetchone()[0]
            report(found > 0, f"planted issue: {name}", f"{found}")

        shown, stored = conn.execute(
            "SELECT (SELECT sum(outstanding_principal) FROM trial_bank_views.loans), "
            "(SELECT sum(outstanding_principal) FROM trial_bank.month_ends WHERE as_of = %s)", [until]).fetchone()
        report(shown == stored, "outstanding principal of the views", f"{shown:,.2f} AZN")
        size = conn.execute(
            "SELECT sum(pg_total_relation_size(c.oid)) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'trial_bank' AND c.relkind = 'r'").fetchone()[0]
        report(True, "size of the trial bank", f"{size / 1024**2:.0f} MB")
        check_grantees(conn, "trial_bank", "trial_bank_views")


def check_reader() -> None:
    print(f"\n-- analytics_reader ({describe('ANALYTICS_DATABASE_URL')})")
    with connect("ANALYTICS_DATABASE_URL", autocommit=True) as conn:
        views = [row[0] for row in conn.execute(
            "SELECT table_name FROM information_schema.views WHERE table_schema = 'trial_bank_views' ORDER BY 1")]
        report(views == VIEWS, "trial_bank_views visible", ", ".join(views))
        for view in views:
            try:
                conn.execute(f"SELECT * FROM trial_bank_views.{view} LIMIT 1").fetchall()
                report(True, f"read trial_bank_views.{view}")
            except psycopg.Error as exc:
                report(False, f"read trial_bank_views.{view}", str(exc).splitlines()[0])
        expect_denied(conn, "read raw table trial_bank.loans", "SELECT * FROM trial_bank.loans LIMIT 1")
        # branches is a simple view (one table), so PostgreSQL would let it be written if privileges allowed.
        expect_denied(conn, "write after disabling read-only",
                      "SET LOCAL transaction_read_only = off; DELETE FROM trial_bank_views.branches")


if __name__ == "__main__":
    sys.exit(run_checks(check_admin, check_reader))
