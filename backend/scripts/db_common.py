"""Shared helpers for the database setup scripts (Phase 1).

Connection URLs come only from environment variables (or backend/.env).
Helpers here never print passwords.
"""

import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
MIGRATIONS_DIR = BACKEND_DIR / "db" / "migrations"
DEFAULT_DATA_DIR = REPO_DIR / "data" / "raw"

# Application roles and the environment variable holding each one's URL.
ROLE_URL_VARS = {
    "analytics_reader": "ANALYTICS_DATABASE_URL",
    "app_writer": "APP_DATABASE_URL",
}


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


# Raw tables in foreign key order (parents first): (table, source file, expected rows).
OLIST_TABLES = [
    ("product_category_name_translation", "product_category_name_translation.csv", 71),
    ("customers", "olist_customers_dataset.csv", 99_441),
    ("sellers", "olist_sellers_dataset.csv", 3_095),
    ("products", "olist_products_dataset.csv", 32_951),
    ("orders", "olist_orders_dataset.csv", 99_441),
    ("order_items", "olist_order_items_dataset.csv", 112_650),
    ("order_payments", "olist_order_payments_dataset.csv", 103_886),
    ("order_reviews", "olist_order_reviews_dataset.csv", 99_224),
    ("geolocation", "olist_geolocation_dataset.csv", 1_000_163),
]
