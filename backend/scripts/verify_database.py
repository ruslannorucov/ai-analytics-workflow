"""Verify the platform's own database: the run history, the users and the access rules.

Usage (from the backend/ folder):
    python scripts/verify_database.py

It needs no data source, so it is the check of a new installation too. A module with data
of its own has its own checks (modules/<name>/scripts).

Checks, as the admin role:
- only the expected roles have privileges on the schema app
Checks, as analytics_reader (the role AI agents will use):
- its sessions start read-only and with bounded query time
- the run history, the users and the sessions are NOT readable, and nothing can be written
Checks, as app_writer:
- run history (analyses and their chats, runs, steps, events, the capability gaps log) and workflow checkpoints can be written
  (inside a transaction that is rolled back); the capability gaps log cannot be deleted
- users, sessions and one-time links can be written, users cannot be deleted
- an entry of the activity log can be added, but not changed, deleted or given another time
- the work of a team is not visible to another one, and nothing can be added to another team

Prints one line per check. Exit code 0 only if every check passes.
"""

import sys
from collections.abc import Callable

import psycopg

from db_common import connect, describe, load_env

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


def check_grantees(conn, *schemas: str) -> None:
    """Nobody but the admin and the two application roles has privileges on these schemas."""
    grantees = {
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT grantee FROM information_schema.role_table_grants "
            "WHERE table_schema = ANY(%s) AND grantee <> current_user",
            [list(schemas)],
        )
    }
    unexpected = grantees - ALLOWED_GRANTEES
    report(not unexpected, f"no unexpected grantees on {', '.join(schemas)}", ", ".join(sorted(unexpected)) or "none")


def run_checks(*checks: Callable[[], None]) -> int:
    """Run the checks and print the total. The exit code: 0 only if every check passes."""
    load_env()
    for check in checks:
        try:
            check()
        except psycopg.Error as exc:  # no connection, or a migration is missing
            report(False, check.__name__, f"{type(exc).__name__}: {str(exc).splitlines()[0]}")
    passed = sum(results)
    print(f"\n{passed}/{len(results)} checks passed.")
    return 0 if passed == len(results) else 1


def check_admin() -> None:
    print(f"\n-- admin ({describe('DATABASE_ADMIN_URL')})")
    with connect("DATABASE_ADMIN_URL", autocommit=True) as conn:
        check_grantees(conn, "app")


def check_reader() -> None:
    print(f"\n-- analytics_reader ({describe('ANALYTICS_DATABASE_URL')})")
    with connect("ANALYTICS_DATABASE_URL", autocommit=True) as conn:
        settings = {name: conn.execute(f"SHOW {name}").fetchone()[0]
                    for name in ("default_transaction_read_only", "statement_timeout")}
        report(settings == {"default_transaction_read_only": "on", "statement_timeout": "30s"},
               "session defaults", ", ".join(f"{k}={v}" for k, v in settings.items()))

        expect_denied(conn, "read run history app.runs", "SELECT * FROM app.runs LIMIT 1")
        expect_denied(conn, "read analyses app.analyses", "SELECT * FROM app.analyses LIMIT 1")
        expect_denied(conn, "read chat app.analysis_messages", "SELECT * FROM app.analysis_messages LIMIT 1")
        expect_denied(conn, "read uploaded files app.uploads", "SELECT * FROM app.uploads LIMIT 1")
        expect_denied(conn, "read report edits app.report_edits", "SELECT * FROM app.report_edits LIMIT 1")
        expect_denied(conn, "read final reports app.final_reports", "SELECT * FROM app.final_reports LIMIT 1")
        expect_denied(conn, "read dashboards app.dashboard_cards", "SELECT * FROM app.dashboard_cards LIMIT 1")
        expect_denied(conn, "read users app.users", "SELECT * FROM app.users LIMIT 1")
        expect_denied(conn, "read sessions app.sessions", "SELECT * FROM app.sessions LIMIT 1")
        expect_denied(conn, "read the activity log app.audit_log", "SELECT * FROM app.audit_log LIMIT 1")
        expect_denied(conn, "read one-time links app.user_links", "SELECT * FROM app.user_links LIMIT 1")
        expect_denied(conn, "create temp table", "CREATE TEMP TABLE hack (id int)")
        # Even if a session switches read-only off, privileges still refuse writes.
        expect_denied(conn, "write after disabling read-only",
                      "SET LOCAL transaction_read_only = off; DELETE FROM app.runs")
        expect_denied(conn, "create table after disabling read-only",
                      "SET LOCAL transaction_read_only = off; CREATE TABLE app.hack (id int)")


def check_writer() -> None:
    print(f"\n-- app_writer ({describe('APP_DATABASE_URL')})")
    with connect("APP_DATABASE_URL") as conn:
        try:
            analysis_id = conn.execute(
                "INSERT INTO app.analyses (title, brief, dataset) VALUES ('verify', 'verify', 'verify') RETURNING id"
            ).fetchone()[0]
            run_id = conn.execute(
                "INSERT INTO app.runs (analysis_id, seq, question, model, dataset, status) "
                "VALUES (%s, 1, 'verify', 'test-model', 'verify', 'running') RETURNING id", [analysis_id]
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
                         "data_at, position) VALUES (%s, %s, %s, 'verify', 'chart', '{}', now(), 1)",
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
            conn.execute("INSERT INTO app.audit_log (user_name, action) VALUES ('verify', 'verify')")
            report(True, "write user, session, one-time link and an entry of the activity log (rolled back)")
        except psycopg.Error as exc:
            report(False, "write users", str(exc).splitlines()[0])
        finally:
            conn.rollback()
        try:
            team_id, other_id = (conn.execute("INSERT INTO app.teams (name) VALUES (%s) RETURNING id", [name]).fetchone()[0]
                                 for name in ("verify", "verify 2"))
            conn.execute("SELECT set_config('app.team_id', %s, true)", [str(team_id)])
            conn.execute("INSERT INTO app.analyses (title, brief, dataset) VALUES ('verify', 'verify', 'verify')")
            own = conn.execute("SELECT count(*) FROM app.analyses").fetchone()[0]
            conn.execute("SELECT set_config('app.team_id', %s, true)", [str(other_id)])
            other = conn.execute("SELECT count(*) FROM app.analyses").fetchone()[0]
            report((own, other) == (1, 0), "a team sees only its own analyses", f"its own {own}, another team {other}")
            expect_denied(conn, "add an analysis to another team",
                          f"INSERT INTO app.analyses (title, brief, dataset, team_id) VALUES ('x', 'x', 'x', '{team_id}')")
        except psycopg.Error as exc:
            report(False, "separate the teams", str(exc).splitlines()[0])
        finally:
            conn.rollback()
        conn.autocommit = True
        expect_denied(conn, "delete teams", "DELETE FROM app.teams")
        expect_denied(conn, "delete users", "DELETE FROM app.users")
        expect_denied(conn, "change the activity log", "UPDATE app.audit_log SET user_name = ''")
        expect_denied(conn, "delete from the activity log", "DELETE FROM app.audit_log")
        expect_denied(conn, "empty the activity log", "TRUNCATE app.audit_log")
        expect_denied(conn, "backdate an entry of the activity log",
                      "INSERT INTO app.audit_log (at, user_name, action) VALUES ('2020-01-01', 'x', 'x')")
        expect_denied(conn, "delete run history", "DELETE FROM app.runs")
        expect_denied(conn, "delete analyses", "DELETE FROM app.analyses")
        expect_denied(conn, "change chat messages", "UPDATE app.analysis_messages SET content = ''")
        expect_denied(conn, "change an uploaded file", "UPDATE app.uploads SET data = ''")
        expect_denied(conn, "delete dashboards", "DELETE FROM app.dashboards")
        expect_denied(conn, "delete uploaded files", "DELETE FROM app.uploads")
        expect_denied(conn, "change the capability gaps log", "DELETE FROM app.capability_gaps")


if __name__ == "__main__":
    sys.exit(run_checks(check_admin, check_reader, check_writer))
