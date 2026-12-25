"""Unit tests (no database): settings from the environment."""

import pytest

from app.config import ConfigError, load_settings

URLS = {
    "ANALYTICS_DATABASE_URL": "postgresql://analytics_reader:ReaderSecret1@db:5432/postgres",
    "APP_DATABASE_URL": "postgresql://app_writer:WriterSecret1@db:5432/postgres",
}


@pytest.fixture
def env(monkeypatch):
    """A clean environment with only the given variables (backend/.env is not read)."""
    for name in ("ANALYTICS_DATABASE_URL", "APP_DATABASE_URL", "DATASETS", "DEFAULT_DATASET", "LLM_MODEL",
                 "LLM_ALLOWED_MODELS", "SQL_MAX_ROWS", "LOG_LEVEL", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def apply(**values):
        for name, value in {**URLS, **values}.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        return load_settings(_env_file=None)

    return apply


def test_defaults(env):
    settings = env()
    assert settings.default_dataset is None  # the installed module chooses (test_datasets.py)
    assert settings.datasets == []  # every bundled template
    assert settings.sql_max_rows == 1000
    assert settings.available_models == ["gemini-flash-latest"]


def test_values_are_converted_to_types(env):
    settings = env(SQL_MAX_ROWS="250", DATASETS="restaurant, ecommerce,,", LOG_LEVEL="debug")
    assert settings.sql_max_rows == 250
    assert settings.datasets == ["restaurant", "ecommerce"]
    assert settings.log_level == "DEBUG"


def test_each_dataset_gets_its_own_schema(env):
    settings = env(SQL_MAX_ROWS="250")
    source = settings.data_source_settings("ecommerce")
    assert (source.schema, source.max_rows) == ("analytics", 250)
    assert source.url == URLS["ANALYTICS_DATABASE_URL"]
    assert settings.data_source_settings("restaurant").allowed_tables is None


def test_empty_value_means_not_set(env):
    assert env(GEMINI_API_KEY="").gemini_api_key is None


def test_missing_url_is_reported_without_secrets(env):
    with pytest.raises(ConfigError) as info:
        env(APP_DATABASE_URL=None)
    message = str(info.value)
    assert "APP_DATABASE_URL: Field required" in message
    assert "ReaderSecret1" not in message


def test_invalid_number_is_reported(env):
    with pytest.raises(ConfigError, match="SQL_MAX_ROWS"):
        env(SQL_MAX_ROWS="0")


def test_secrets_are_hidden(env):
    settings = env(GEMINI_API_KEY="KeySecret1")
    text = repr(settings) + str(settings.model_dump())
    for secret in ("ReaderSecret1", "WriterSecret1", "KeySecret1"):
        assert secret not in text
    assert "ReaderSecret1" not in repr(settings.data_source_settings("ecommerce"))


def test_model_list(env):
    settings = env(LLM_MODEL="model-b", LLM_ALLOWED_MODELS="model-a,model-b")
    assert settings.available_models == ["model-b", "model-a"]
    with pytest.raises(ConfigError, match="LLM_MODEL must be one of LLM_ALLOWED_MODELS"):
        env(LLM_MODEL="model-c", LLM_ALLOWED_MODELS="model-a,model-b")
