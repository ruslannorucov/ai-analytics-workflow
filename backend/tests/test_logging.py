"""JSON logs: one object per line, tagged with the run they belong to."""

import io
import json
import logging

import pytest
from fakes import FakeLlm
from test_workflow import PLAN, QUESTION, REPORT, SQL, data_source  # noqa: F401  (data_source is a fixture)

from app.logging_config import JsonFormatter, _RunIdFilter, configure_logging, run_context
from app.workflow.runner import WorkflowRunner


@pytest.fixture
def json_lines():
    """Captures what the "app" loggers write, formatted as in production."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(_RunIdFilter())
    app_logger = logging.getLogger("app")
    app_logger.addHandler(handler)
    previous = app_logger.level
    app_logger.setLevel(logging.INFO)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    app_logger.removeHandler(handler)
    app_logger.setLevel(previous)


def test_a_line_is_one_json_object_with_run_id_extras_and_traceback(json_lines):
    log = logging.getLogger("app.test")
    log.info("outside a run")
    with run_context("run-1"):
        log.warning("inside a run: %d rows", 3, extra={"node": "sql_analysis"})
        try:
            raise ValueError("bad\nvalue")
        except ValueError:
            log.exception("it failed")

    outside, inside, failed = json_lines()
    assert "run_id" not in outside and outside["message"] == "outside a run"
    assert inside == {**inside, "level": "WARNING", "logger": "app.test", "message": "inside a run: 3 rows",
                      "run_id": "run-1", "node": "sql_analysis"}
    assert inside["time"].endswith("Z")
    assert failed["run_id"] == "run-1" and "ValueError: bad" in failed["exception"]


def test_every_line_of_a_run_carries_its_id(json_lines, db_settings, data_source, repository):  # noqa: F811
    llm = FakeLlm({"OrchestratorDecision": [PLAN], "SqlProposal": [SQL], "InsightReport": [REPORT]})
    runner = WorkflowRunner(db_settings, data_source, repository, llm_factory=lambda *args: llm)
    run = repository.create_run(QUESTION, db_settings.llm_model)
    runner.start(run.id)

    lines = [line for line in json_lines() if line["logger"] != "app.history.repository"]
    assert lines and all(line.get("run_id") == str(run.id) for line in lines)
    assert any("waiting for SQL approval" in line["message"] for line in lines)


def test_configure_logging_formats(capsys):
    configure_logging("INFO", "json")
    logging.getLogger("uvicorn.error").info("server started")
    assert json.loads(capsys.readouterr().err.splitlines()[-1])["message"] == "server started"
    configure_logging("INFO", "text")
    logging.getLogger("app.test").info("plain")
    assert capsys.readouterr().err.strip().endswith("INFO    app.test: plain")
