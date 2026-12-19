"""Create the application roles and apply the SQL migrations.

Usage (from the backend/ folder):
    python scripts/setup_database.py

Steps:
1. Create (or update the password of) the roles analytics_reader and app_writer,
   using the user names and passwords in ANALYTICS_DATABASE_URL and APP_DATABASE_URL.
2. Apply every file in db/migrations/ that has not been applied yet, in name
   order, each in its own transaction. Applied files are recorded with a
   checksum in public.schema_migrations; editing an applied file is an error
   (write a new migration instead).

Connects with DATABASE_ADMIN_URL. Safe to run again: it only does what is missing.
"""

import hashlib
import sys

from psycopg import sql

from db_common import MIGRATIONS_DIR, ROLE_URL_VARS, connect, describe, load_env, role_credentials


def ensure_roles(conn) -> None:
    for expected_role, env_var in ROLE_URL_VARS.items():
        role, password = role_credentials(env_var)
        if role != expected_role:
            sys.exit(f"[FAIL] roles: {env_var} must use the role {expected_role!r}, found {role!r}")
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role]).fetchone()
        verb = "ALTER" if exists else "CREATE"
        # Role names and passwords cannot be query parameters in DDL, so they are
        # quoted safely on the client with sql.Identifier / sql.Literal.
        conn.execute(
            sql.SQL(verb + " ROLE {} WITH LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )
        print(f"[ OK ] role {role}: {'password updated' if exists else 'created'}")


def apply_migrations(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS public.schema_migrations (
            filename   text PRIMARY KEY,
            checksum   text        NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    applied = dict(conn.execute("SELECT filename, checksum FROM public.schema_migrations").fetchall())

    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not files:
        sys.exit(f"[FAIL] migrations: no .sql files in {MIGRATIONS_DIR}")

    for path in files:
        body = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if path.name in applied:
            if applied[path.name] != checksum:
                sys.exit(f"[FAIL] migration {path.name} was changed after it was applied; add a new migration instead")
            print(f"[SKIP] {path.name} (already applied)")
            continue
        with conn.transaction():
            conn.execute(body)
            conn.execute(
                "INSERT INTO public.schema_migrations (filename, checksum) VALUES (%s, %s)",
                [path.name, checksum],
            )
        print(f"[ OK ] {path.name} applied")


def main() -> int:
    load_env()
    print(f"Connecting as {describe('DATABASE_ADMIN_URL')}")
    # autocommit: each statement or explicit transaction() block commits on its own.
    with connect("DATABASE_ADMIN_URL", autocommit=True) as conn:
        ensure_roles(conn)
        apply_migrations(conn)
    print("Database setup complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
