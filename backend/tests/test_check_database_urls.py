"""Tests for scripts/check_database_urls.py (shape checks only, no database needed)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_database_urls import check_urls  # noqa: E402

HOST = "aws-0-eu-west-1.pooler.supabase.com"
READER_PW = "Reader0123456789abc"
WRITER_PW = "Writer0123456789xyz"


def supabase_env(**overrides):
    env = {
        "DATABASE_ADMIN_URL": f"postgresql://postgres.abcref:AdminPass123@{HOST}:5432/postgres",
        "ANALYTICS_DATABASE_URL": f"postgresql://analytics_reader.abcref:{READER_PW}@{HOST}:5432/postgres",
        "APP_DATABASE_URL": f"postgresql://app_writer.abcref:{WRITER_PW}@{HOST}:5432/postgres",
    }
    env.update(overrides)
    return env


def problems_of(env):
    return check_urls(env)[1]


def test_valid_supabase_urls_pass():
    oks, problems = check_urls(supabase_env())
    assert problems == []
    assert len(oks) == 3
    assert all(READER_PW not in line and WRITER_PW not in line for line in oks)


def test_plain_postgres_urls_pass():
    env = {
        "DATABASE_ADMIN_URL": "postgresql://postgres:localdev@localhost:5432/postgres",
        "ANALYTICS_DATABASE_URL": f"postgresql://analytics_reader:{READER_PW}@localhost:5432/postgres",
        "APP_DATABASE_URL": f"postgresql+psycopg://app_writer:{WRITER_PW}@localhost:5432/postgres",
    }
    assert problems_of(env) == []


def test_missing_variable():
    env = supabase_env()
    del env["APP_DATABASE_URL"]
    assert problems_of(env) == ["APP_DATABASE_URL is not set"]


def test_placeholder_left_in():
    env = supabase_env(DATABASE_ADMIN_URL=f"postgresql://postgres.abcref:[YOUR-PASSWORD]@{HOST}:5432/postgres")
    assert any("placeholder" in p for p in problems_of(env))


def test_direct_connection_is_refused():
    env = supabase_env(DATABASE_ADMIN_URL="postgresql://postgres:AdminPass123@db.abcref.supabase.co:5432/postgres")
    assert any("direct connection" in p for p in problems_of(env))


def test_transaction_mode_port_is_refused():
    env = supabase_env(
        ANALYTICS_DATABASE_URL=f"postgresql://analytics_reader.abcref:{READER_PW}@{HOST}:6543/postgres"
    )
    assert any("port 6543" in p for p in problems_of(env))


def test_wrong_role_and_missing_ref():
    env = supabase_env(APP_DATABASE_URL=f"postgresql://postgres:{WRITER_PW}@{HOST}:5432/postgres")
    found = problems_of(env)
    assert any("must log in as app_writer" in p for p in found)
    assert any("<project-ref>" in p for p in found)


def test_project_refs_must_match():
    env = supabase_env(
        ANALYTICS_DATABASE_URL=f"postgresql://analytics_reader.otherref:{READER_PW}@{HOST}:5432/postgres"
    )
    assert any("project ref" in p for p in problems_of(env))


@pytest.mark.parametrize("password", ["short1", "has-a-dash-0123456789", "pass_with_underscore123"])
def test_weak_role_password(password):
    env = supabase_env(
        ANALYTICS_DATABASE_URL=f"postgresql://analytics_reader.abcref:{password}@{HOST}:5432/postgres"
    )
    found = problems_of(env)
    assert any("letters and digits only" in p for p in found)
    assert all(password not in p for p in found)


def test_reused_password():
    env = supabase_env(APP_DATABASE_URL=f"postgresql://app_writer.abcref:{READER_PW}@{HOST}:5432/postgres")
    assert any("own password" in p for p in problems_of(env))
