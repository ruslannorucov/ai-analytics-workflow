"""Data Source configuration, read from environment variables (or backend/.env).

Phase 3 moves application settings to pydantic-settings; this small dataclass
keeps the Data Source Layer usable on its own until then.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from .errors import DataSourceConfigError

BACKEND_DIR = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class DataSourceSettings:
    url: str = field(repr=False)  # contains the password: never printed or logged
    schema: str = "analytics"
    allowed_tables: list[str] | None = None  # None = every table/view the role can read in schema
    max_rows: int = 1000
    timeout_seconds: int = 30

    @classmethod
    def from_env(cls, load_dotenv_file: bool = True) -> "DataSourceSettings":
        """Read the analytics data source settings.

        ANALYTICS_DATABASE_URL   connection URL of the read-only role (required)
        ANALYTICS_SCHEMA         schema with the approved views (default: analytics)
        ANALYTICS_ALLOWED_TABLES optional comma-separated allowlist inside that schema
        SQL_MAX_ROWS             most rows one query may return (default: 1000)
        SQL_TIMEOUT_SECONDS      per-query timeout (default: 30)
        """
        if load_dotenv_file:
            load_dotenv(BACKEND_DIR / ".env", override=False)
        url = os.getenv("ANALYTICS_DATABASE_URL", "").strip()
        if not url:
            raise DataSourceConfigError("ANALYTICS_DATABASE_URL is not set.")
        tables = [t.strip() for t in os.getenv("ANALYTICS_ALLOWED_TABLES", "").split(",") if t.strip()]
        return cls(
            url=url,
            schema=os.getenv("ANALYTICS_SCHEMA", "analytics").strip() or "analytics",
            allowed_tables=tables or None,
            max_rows=_positive_int("SQL_MAX_ROWS", 1000),
            timeout_seconds=_positive_int("SQL_TIMEOUT_SECONDS", 30),
        )


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise DataSourceConfigError(f"{name} must be a whole number, got {raw!r}.") from None
    if value < 1:
        raise DataSourceConfigError(f"{name} must be at least 1, got {value}.")
    return value
