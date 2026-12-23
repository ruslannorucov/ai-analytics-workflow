"""The roles step of scripts/setup_database.py, with a role of its own on the test database."""

import os
import sys
from pathlib import Path

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import setup_database  # noqa: E402
from db_common import libpq_url, require_env  # noqa: E402

ROLE, ENV_VAR = "setup_test_role", "SETUP_TEST_DATABASE_URL"


@pytest.fixture
def admin(monkeypatch):
    if not os.environ.get("DATABASE_ADMIN_URL"):
        pytest.skip("DATABASE_ADMIN_URL is not set")
    monkeypatch.setattr(setup_database, "ROLE_URL_VARS", {ROLE: ENV_VAR})
    with psycopg.connect(libpq_url(require_env("DATABASE_ADMIN_URL")), autocommit=True) as conn:
        conn.execute(f"DROP ROLE IF EXISTS {ROLE}")
        yield conn
        conn.execute(f"DROP ROLE IF EXISTS {ROLE}")


def test_a_working_password_is_not_set_again(admin, monkeypatch):
    server = require_env("DATABASE_ADMIN_URL").rsplit("@", 1)[1]

    def stored_after(password):
        monkeypatch.setenv(ENV_VAR, f"postgresql://{ROLE}:{password}@{server}")
        setup_database.ensure_roles(admin)
        assert setup_database.can_log_in(ENV_VAR)
        return admin.execute("SELECT rolpassword FROM pg_authid WHERE rolname = %s", [ROLE]).fetchone()[0]

    created = stored_after("First0123456789abc")
    # Setting the same password again would store a new hash, and a pooler that remembers the
    # old login would lose the database.
    assert stored_after("First0123456789abc") == created
    assert stored_after("Second0123456789xyz") != created
