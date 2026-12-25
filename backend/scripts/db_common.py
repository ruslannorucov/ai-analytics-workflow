"""Shared helpers for the database setup scripts (Phase 1).

Connection URLs come only from environment variables (or backend/.env).
Helpers here never print passwords.
"""

import itertools
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Application roles and the environment variable holding each one's URL.
ROLE_URL_VARS = {
    "analytics_reader": "ANALYTICS_DATABASE_URL",
    "app_writer": "APP_DATABASE_URL",
}


def migration_files(backend: Path = BACKEND_DIR) -> list[Path]:
    """The migrations of the core and of every installed module, in the order of their numbers.

    The numbers run through all of them: a module's views may need the tables before them.
    schema_migrations knows a file by its name, so two files may not share a number.
    """
    files = sorted([*backend.glob("db/migrations/*.sql"), *backend.glob("modules/*/migrations/*.sql")],
                   key=lambda path: path.name)
    for first, second in itertools.pairwise(files):
        if first.name.split("_")[0] == second.name.split("_")[0]:
            sys.exit(f"[FAIL] migrations: {first.relative_to(backend)} and {second.relative_to(backend)} "
                     "have the same number")
    return files


def load_env() -> None:
    """Load backend/.env without overriding variables that are already set."""
    load_dotenv(BACKEND_DIR / ".env", override=False)


def require_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        sys.exit(f"[FAIL] config: environment variable {name} is not set")
    return value


def libpq_url(url: str) -> str:
    """Accept SQLAlchemy-style URLs (postgresql+psycopg://) as well as plain ones."""
    parsed = make_url(url)
    return parsed.set(drivername="postgresql").render_as_string(hide_password=False)


def connect(env_var: str, **kwargs) -> psycopg.Connection:
    """Open a connection; a failed login ends the script with a hint instead of a traceback."""
    try:
        return psycopg.connect(libpq_url(require_env(env_var)), connect_timeout=10, **kwargs)
    except psycopg.OperationalError as exc:
        message = str(exc)
        if "password authentication failed" in message:
            hint = (
                "the database refused the password in this URL. For DATABASE_ADMIN_URL it is the "
                "database password (Supabase: Project Settings > Database), not the account password; "
                "after a reset, update the URL. Role passwords are set by setup_database.py."
            )
        elif "timeout" in message or "could not translate host name" in message:
            hint = "the database server could not be reached; check the host and port in this URL."
        else:
            hint = message.strip().splitlines()[-1]
        sys.exit(f"[FAIL] connection with {env_var} ({describe(env_var)}): {hint}")


def role_credentials(env_var: str) -> tuple[str, str]:
    """Return (role name, password) from a connection URL.

    Supabase's pooler expects user names like "analytics_reader.<project-ref>";
    the database role itself is the part before the first dot.
    """
    parsed = make_url(require_env(env_var))
    if not parsed.username or not parsed.password:
        sys.exit(f"[FAIL] config: {env_var} must contain a user name and a password")
    return parsed.username.split(".", 1)[0], parsed.password


def describe(env_var: str) -> str:
    """Host and user of a URL, safe to print."""
    parsed = make_url(require_env(env_var))
    return f"{parsed.username}@{parsed.host}"
