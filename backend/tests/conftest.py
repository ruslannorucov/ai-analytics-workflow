"""Shared fixtures for the tests that need the Phase 1 database."""

import os

import pytest

# Most tests are about what the platform does, not about who may do it: without logins, as on a
# developer's machine. The tests of the logins and roles choose another mode themselves.
os.environ["ACCESS_MODE"] = "open"

from app.config import ConfigError, load_settings
from app.datasets import DatasetCatalog, load_templates
from app.datasource import DataSourceConnectionError, create_data_source
from app.history import RunHistoryUnavailableError, RunRepository


@pytest.fixture(scope="session")
def db_settings():
    """Settings from the environment or backend/.env; skips the test when not configured."""
    try:
        # The workflow tests use Olist SQL, so their runs analyse the e-commerce dataset by default.
        # Most tests follow the SQL approval only; the plan approval tests switch it on.
        return load_settings(default_dataset="ecommerce", plan_approval=False)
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


@pytest.fixture(scope="session")
def data_source(db_settings):
    """The read-only Data Source of the e-commerce (Olist) dataset."""
    source = create_data_source(db_settings.data_source_settings("ecommerce"))
    try:
        source.get_schema()
    except DataSourceConnectionError as exc:
        pytest.skip(f"analytics database not reachable: {exc}")
    yield source
    source.close()


@pytest.fixture(scope="session")
def datasets(db_settings, data_source):
    """Every bundled dataset; e-commerce (the default) shares the data_source fixture."""
    catalog = DatasetCatalog(
        load_templates(),
        lambda t: data_source if t.id == "ecommerce" else create_data_source(db_settings.data_source_settings(t)),
        default="ecommerce",
    )
    yield catalog
    catalog.close()
