"""The data sources of an installation: templates in a folder of its own, a database user for each connection."""

import tomllib
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from app.config import ConfigError, load_settings
from app.datasets import DatasetCatalog, DatasetError
from app.datasets.check import Level, check_dataset
from app.datasets.model import DatasetTemplate
from app.datasource import create_data_source

EXAMPLE = Path(__file__).resolve().parents[2] / "install" / "data-sources" / "example.toml.txt"
MINE = """
id = "mine"
name = "Mine"
description = "Loans."
domain = "banking"
schema = "trial_bank_views"
connection = "collections"
allowed_views = ["loans"]
"""
URL = "postgresql://collections_reader:Secret1@db.example/warehouse"


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "mine.toml").write_text(MINE, encoding="utf-8")
    (tmp_path / "example.toml.txt").write_text("not a template", encoding="utf-8")
    return tmp_path


def test_a_connection_is_a_setting(monkeypatch, folder):
    monkeypatch.setenv("CONNECTIONS__COLLECTIONS", URL)
    monkeypatch.setenv("DATASETS_DIR", str(folder))
    settings = load_settings()
    assert settings.data_source_settings("mine").url == URL
    assert settings.data_source_settings("bank").url == settings.analytics_database_url.get_secret_value()
    assert "Secret1" not in f"{settings!r} {settings.data_source_settings('mine')!r}"
    catalog = DatasetCatalog.from_settings(settings)
    assert {"mine", "bank"} <= set(catalog.ids)
    catalog.close()


def test_a_connection_that_is_not_set_stops_the_start(folder):
    """Never the usual database instead: its user reads other data."""
    with pytest.raises(ConfigError, match="CONNECTIONS__COLLECTIONS is not set"):
        DatasetCatalog.from_settings(load_settings(datasets_dir=folder))


def test_the_folder_has_to_be_there_and_its_names_are_free(folder):
    with pytest.raises(DatasetError, match="not a folder"):
        DatasetCatalog.from_settings(load_settings(datasets_dir=folder / "x"))
    (folder / "bank.toml").write_text(MINE.replace('"mine"', '"bank"'), encoding="utf-8")
    with pytest.raises(DatasetError, match="two dataset templates bank.toml"):
        DatasetCatalog.from_settings(load_settings(datasets_dir=folder))


def test_the_example_is_a_valid_template():
    template = DatasetTemplate.model_validate(tomllib.loads(EXAMPLE.read_text(encoding="utf-8")))
    assert (template.id, template.connection) == ("collections", "collections")


# -- the check for whoever writes a template --------------------------------------------------------------


def findings(db_settings, url=None, **changes):
    template = DatasetTemplate.model_validate(tomllib.loads(MINE) | changes)
    settings = db_settings.model_copy(update={"connections": {"collections": url or db_settings.analytics_database_url}})
    source = create_data_source(settings.data_source_settings(template))
    try:
        return list(check_dataset(template, source))
    finally:
        source.close()


def test_every_installed_template_passes(datasets):
    for template in datasets.templates:
        failed = [f for f in check_dataset(template, datasets.data_source(template.id)) if f.level is Level.FAIL]
        assert not failed, template.id


def test_the_check_finds_what_does_not_fit(db_settings, datasets):
    texts = [f.text for f in findings(
        db_settings, coverage={"view": "loans", "column": "day"},
        dimensions=[{"name": "team", "view": "teams", "column": "name", "description": "x"}],
        metrics=[{"name": "sum", "description": "x", "view": "loans", "expression": "sum(nothing)"}],
    ) if f.level is Level.FAIL]
    assert "[coverage] names loans.day, which the user cannot see" in texts
    assert "the template names the view teams, which the user cannot see" in texts
    assert any(text.startswith("metric sum: ") for text in texts)


def test_a_user_that_can_write_fails_the_check(db_settings, datasets):
    """Its rights are the first of the layers, and the platform cannot give them."""
    writer = db_settings.app_database_url
    source = create_data_source(db_settings.model_copy(update={"connections": {"collections": writer}})
                                .data_source_settings(DatasetTemplate.model_validate(tomllib.loads(MINE))))
    try:
        assert "it may change app." in source.too_many_rights()
    finally:
        source.close()
    assert datasets.data_source("bank").too_many_rights() is None


def test_a_wrong_password_is_said_and_not_shown(db_settings, datasets):
    from pydantic import SecretStr

    url = make_url(db_settings.analytics_database_url.get_secret_value()).set(password="WrongSecret1")
    [found] = findings(db_settings, SecretStr(url.render_as_string(hide_password=False)))
    assert found.level is Level.FAIL and "WrongSecret1" not in found.text
