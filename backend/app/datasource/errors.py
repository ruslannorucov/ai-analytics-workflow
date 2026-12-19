"""Errors raised by the Data Source Layer.

Every error is a DataSourceError, so callers (agents, API) can catch one type.
Messages never contain connection URLs or passwords, so they are safe to log,
show in the UI and send back to the LLM as feedback.
"""


class DataSourceError(Exception):
    """Base class for every Data Source Layer error."""


class DataSourceConfigError(DataSourceError):
    """The configuration is missing or invalid (e.g. no URL, unsupported database)."""


class DataSourceConnectionError(DataSourceError):
    """The database could not be reached or refused the login."""


class QueryRejectedError(DataSourceError):
    """The SQL guard refused the query before it reached the database.

    `code` is a stable machine-readable reason (e.g. "table_not_allowed"), useful
    for agents that regenerate SQL; the message explains it in plain English.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class QueryTimeoutError(DataSourceError):
    """The query ran longer than the configured timeout and was cancelled."""


class QueryExecutionError(DataSourceError):
    """The database accepted the query but failed to run it (e.g. unknown column)."""
