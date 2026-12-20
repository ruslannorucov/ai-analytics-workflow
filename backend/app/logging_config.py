"""Logging setup: readable text locally, one JSON object per line in production.

LOG_FORMAT=text (default): "2026-12-20 11:00:00 INFO    app.workflow.run: Run ... started"
LOG_FORMAT=json:           {"time": "2026-12-20T11:00:00.123Z", "level": "INFO",
                            "logger": "app.workflow.run", "message": "Run ... started",
                            "run_id": "3f9a...", ...}

JSON lines can be searched and filtered by field in a log viewer (for example
every line of one run: run_id = "3f9a..."), and a traceback stays inside its
line instead of spreading over many lines.

run_id comes from a context variable: the runner sets it while it executes a
run (run_context), so every log line written during that run carries it,
including lines from the LLM layer and the Data Source Layer, which do not know
about runs.
"""

import contextvars
import datetime as dt
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("run_id", default=None)

# Attributes every LogRecord has; anything else was passed with extra={...}.
_STANDARD_ATTRIBUTES = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime"}


@contextmanager
def run_context(run_id) -> Iterator[None]:
    """Tag every log line written inside this block with `run_id`."""
    token = _run_id.set(str(run_id))
    try:
        yield
    finally:
        _run_id.reset(token)


class _RunIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "run_id"):
            record.run_id = _run_id.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": dt.datetime.fromtimestamp(record.created, dt.UTC).isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if getattr(record, "run_id", None):
            entry["run_id"] = record.run_id
        for key, value in vars(record).items():  # extra={...} fields
            if key not in _STANDARD_ATTRIBUTES and key != "run_id" and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", log_format: Literal["text", "json"] = "text") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if log_format == "json" else logging.Formatter(LOG_FORMAT))
    handler.addFilter(_RunIdFilter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # Uvicorn's own loggers print through the same handler, so the server's lines
    # (startup, access log) are JSON too.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
    # Libraries log a lot at DEBUG; keep their noise down unless they warn.
    for noisy in ("sqlalchemy", "httpx", "httpx2", "httpcore", "httpcore2", "psycopg.pool"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
