"""Shared fixtures for the tests that need the Phase 1 database."""

import pytest

from app.config import ConfigError, load_settings
from app.history import RunHistoryUnavailableError, RunRepository


@pytest.fixture(scope="session")
def db_settings():
    """Settings from the environment or backend/.env; skips the test when not configured."""
    try:
        return load_settings()
    except ConfigError:
        pytest.skip("database URLs are not configured")


@pytest.fixture(scope="session")
def repository(db_settings):
    repo = RunRepository(db_settings.app_database_url.get_secret_value())
    try:
        repo.ping()
    except RunHistoryUnavailableError as exc:
        pytest.skip(f"run history database not reachable: {exc}")
    yield repo
    repo.close()
