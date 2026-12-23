"""Verify the Phase 1 database: data, relationships and access rules.

Usage (from the backend/ folder):
    python scripts/verify_database.py

Checks, as the admin role:
- every raw table has the expected number of rows
- the foreign keys exist, and only expected roles have privileges on our schemas
Checks, as analytics_reader (the role AI agents will use):
- every analytics view can be read; a sample delivery query works
- raw tables and run history are NOT readable
- writing, creating tables, and switching off read-only are all refused
Checks, as app_writer:
- run history (analyses and their chats, runs, steps, events, the capability gaps log) and workflow checkpoints can be written
  (inside a transaction that is rolled back); the capability gaps log cannot be deleted
- users, sessions and one-time links can be written, users cannot be deleted
- company data is NOT readable

Prints one line per check. Exit code 0 only if every check passes.
"""

import sys

import psycopg

from db_common import OLIST_TABLES, connect, describe, load_env

ALLOWED_GRANTEES = {"analytics_reader", "app_writer"}
results: list[bool] = []


def report(ok: bool, name: str, detail: str = "") -> None:
    results.append(ok)
    print(f"{'[ OK ]' if ok else '[FAIL]'} {name}{': ' + detail if detail else ''}")


def expect_denied(conn, name: str, statement: str) -> None:
    """Run a statement that must fail with a permission or read-only error."""
    try:
        with conn.transaction():
            conn.execute(statement)
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction,
            psycopg.errors.UndefinedTable) as exc:
        report(True, name, f"refused ({type(exc).__name__})")
        return
    except psycopg.Error as exc:
        report(False, name, f"unexpected error {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return
    report(False, name, "statement was ALLOWED")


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

        grantees = {
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT grantee FROM information_schema.role_table_grants "
                "WHERE table_schema IN ('olist', 'analytics', 'app', 'restaurant', 'restaurant_analytics') "
                "AND grantee <> current_user"
            )
        }
        unexpected = grantees - ALLOWED_GRANTEES
        report(not unexpected, "no unexpected grantees", ", ".join(sorted(unexpected)) or "none")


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

        settings = {
            name: conn.execute(f"SHOW {name}").fetchone()[0]
            for name in ("default_transaction_read_only", "statement_timeout", "search_path")
        }
        report(settings["default_transaction_read_only"] == "on" and settings["statement_timeout"] == "30s",
               "session defaults", ", ".join(f"{k}={v}" for k, v in settings.items()))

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
        expect_denied(conn, "read run history app.runs", "SELECT * FROM app.runs LIMIT 1")
        expect_denied(conn, "read analyses app.analyses", "SELECT * FROM app.analyses LIMIT 1")
        expect_denied(conn, "read chat app.analysis_messages", "SELECT * FROM app.analysis_messages LIMIT 1")
        expect_denied(conn, "read uploaded files app.uploads", "SELECT * FROM app.uploads LIMIT 1")
        expect_denied(conn, "read report edits app.report_edits", "SELECT * FROM app.report_edits LIMIT 1")
        expect_denied(conn, "read final reports app.final_reports", "SELECT * FROM app.final_reports LIMIT 1")
        expect_denied(conn, "read dashboards app.dashboard_cards", "SELECT * FROM app.dashboard_cards LIMIT 1")
        expect_denied(conn, "read users app.users", "SELECT * FROM app.users LIMIT 1")
        expect_denied(conn, "read sessions app.sessions", "SELECT * FROM app.sessions LIMIT 1")
        expect_denied(conn, "read one-time links app.user_links", "SELECT * FROM app.user_links LIMIT 1")
        expect_denied(conn, "create table", "CREATE TABLE analytics.hack (id int)")
        expect_denied(conn, "create temp table", "CREATE TEMP TABLE hack (id int)")
        expect_denied(conn, "delete through a view", "DELETE FROM analytics.orders")
        # Even if a session switches read-only off, privileges still refuse writes.
        expect_denied(conn, "write after disabling read-only",
                      "SET LOCAL transaction_read_only = off; DELETE FROM analytics.orders")
        expect_denied(conn, "create table after disabling read-only",
                      "SET LOCAL transaction_read_only = off; CREATE TABLE analytics.hack (id int)")


def check_writer() -> None:
    print(f"\n-- app_writer ({describe('APP_DATABASE_URL')})")
    with connect("APP_DATABASE_URL") as conn:
        try:
            analysis_id = conn.execute(
                "INSERT INTO app.analyses (title, brief, dataset) VALUES ('verify', 'verify', 'ecommerce') RETURNING id"
            ).fetchone()[0]
            run_id = conn.execute(
                "INSERT INTO app.runs (analysis_id, seq, question, model, dataset, status) "
                "VALUES (%s, 1, 'verify', 'test-model', 'ecommerce', 'running') RETURNING id", [analysis_id]
            ).fetchone()[0]
            conn.execute("INSERT INTO app.run_steps (run_id, node_id, status) VALUES (%s, 'orchestrator', 'running')", [run_id])
            conn.execute("INSERT INTO app.run_events (run_id, seq, event_type, node_id) VALUES (%s, 1, 'run_started', NULL)", [run_id])
            conn.execute("INSERT INTO app.run_steps (run_id, node_id, status) VALUES (%s, 'insight', 'skipped')", [run_id])
            conn.execute("INSERT INTO app.capability_gaps (run_id, node_id, kind, request, reason) "
                         "VALUES (%s, 'orchestrator', 'capability', 'verify', 'verify')", [run_id])
            conn.execute("UPDATE app.runs SET status = 'completed', finished_at = now() WHERE id = %s", [run_id])
            conn.execute("INSERT INTO app.analysis_messages (analysis_id, seq, role, kind, content, run_id) "
                         "VALUES (%s, 1, 'assistant', 'calculation', 'verify', %s)", [analysis_id, run_id])
            conn.execute("UPDATE app.analyses SET hidden_at = now() WHERE id = %s", [analysis_id])
            conn.execute("INSERT INTO app.uploads (id, name, filename, size_bytes, profile, data) "
                         "VALUES ('file_000000000000', 'verify', 'verify.csv', 1, '{}', '\\x00')")
            conn.execute("UPDATE app.uploads SET hidden_at = now() WHERE id = 'file_000000000000'")
            conn.execute("INSERT INTO app.report_edits (run_id, version, charts, source) VALUES (%s, 1, '[]', 'panel')",
                         [run_id])
            conn.execute("DELETE FROM app.report_edits WHERE run_id = %s", [run_id])
            conn.execute("INSERT INTO app.final_reports (analysis_id, version, run_ids, content, source, model) "
                         "VALUES (%s, 1, ARRAY[%s]::uuid[], '{}', 'button', 'test-model')", [analysis_id, run_id])
            conn.execute("INSERT INTO app.analysis_messages (analysis_id, seq, role, kind, content) "
                         "VALUES (%s, 2, 'assistant', 'final_report', 'verify')", [analysis_id])
            dashboard_id = conn.execute("INSERT INTO app.dashboards (title) VALUES ('verify') RETURNING id").fetchone()[0]
            conn.execute("INSERT INTO app.dashboard_cards (dashboard_id, analysis_id, run_id, dataset, kind, content, "
                         "data_at, position) VALUES (%s, %s, %s, 'ecommerce', 'chart', '{}', now(), 1)",
                         [dashboard_id, analysis_id, run_id])
            conn.execute("DELETE FROM app.dashboard_cards WHERE dashboard_id = %s", [dashboard_id])
            conn.execute("UPDATE app.dashboards SET hidden_at = now() WHERE id = %s", [dashboard_id])
            report(True, "write analysis, run, steps, event, chat message, upload, report edit, final report, "
                         "capability gap, dashboard and card (rolled back)")
        except psycopg.Error as exc:
            report(False, "write run history", str(exc).splitlines()[0])
        finally:
            conn.rollback()
        try:
            conn.execute(
                "INSERT INTO app.checkpoints (thread_id, checkpoint_id, checkpoint) VALUES ('verify', '1', '{}')"
            )
            conn.execute("DELETE FROM app.checkpoints WHERE thread_id = 'verify'")
            report(True, "write and delete workflow checkpoints (rolled back)")
        except psycopg.Error as exc:
            report(False, "write workflow checkpoints", str(exc).splitlines()[0])
        finally:
            conn.rollback()
        try:
            user_id = conn.execute("INSERT INTO app.users (email, name, role) "
                                   "VALUES ('verify@example.invalid', 'verify', 'viewer') RETURNING id").fetchone()[0]
            conn.execute("INSERT INTO app.sessions (token_hash, user_id, expires_at) VALUES ('verify', %s, now())", [user_id])
            conn.execute("DELETE FROM app.sessions WHERE user_id = %s", [user_id])
            conn.execute("INSERT INTO app.user_links (user_id, token_hash, expires_at) VALUES (%s, 'verify', now())", [user_id])
            conn.execute("DELETE FROM app.user_links WHERE user_id = %s", [user_id])
            conn.execute("UPDATE app.users SET active = false WHERE id = %s", [user_id])
            report(True, "write user, session and one-time link (rolled back)")
        except psycopg.Error as exc:
            report(False, "write users", str(exc).splitlines()[0])
        finally:
            conn.rollback()
        conn.autocommit = True
        expect_denied(conn, "delete users", "DELETE FROM app.users")
        expect_denied(conn, "delete run history", "DELETE FROM app.runs")
        expect_denied(conn, "delete analyses", "DELETE FROM app.analyses")
        expect_denied(conn, "change chat messages", "UPDATE app.analysis_messages SET content = ''")
        expect_denied(conn, "change an uploaded file", "UPDATE app.uploads SET data = ''")
        expect_denied(conn, "delete dashboards", "DELETE FROM app.dashboards")
        expect_denied(conn, "delete uploaded files", "DELETE FROM app.uploads")
        expect_denied(conn, "change the capability gaps log", "DELETE FROM app.capability_gaps")
        expect_denied(conn, "read company data analytics.orders", "SELECT * FROM analytics.orders LIMIT 1")
        expect_denied(conn, "read raw table olist.orders", "SELECT * FROM olist.orders LIMIT 1")


def main() -> int:
    load_env()
    for check in (check_admin, check_reader, check_writer):
        try:
            check()
        except psycopg.OperationalError as exc:
            report(False, f"{check.__name__}: connection", str(exc).splitlines()[0])
    passed = sum(results)
    print(f"\n{passed}/{len(results)} checks passed.")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
