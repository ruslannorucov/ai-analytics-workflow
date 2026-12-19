"""Create the right DataSource from configuration.

The database type is read from the URL scheme (postgresql://, oracle://, ...).
Supporting a new database means writing its DataSource subclass and adding one
line to DATA_SOURCE_TYPES; agents and the API do not change.
"""

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from .base import DataSource
from .config import DataSourceSettings
from .errors import DataSourceConfigError
from .postgres import PostgresDataSource

DATA_SOURCE_TYPES: dict[str, type[DataSource]] = {
    "postgresql": PostgresDataSource,  # also matches postgres:// and postgresql+psycopg://
}


def create_data_source(settings: DataSourceSettings | None = None) -> DataSource:
    settings = settings or DataSourceSettings.from_env()
    try:
        backend = make_url(settings.url).get_backend_name()
    except ArgumentError:
        raise DataSourceConfigError("The analytics database URL is not a valid connection URL.") from None
    backend = "postgresql" if backend == "postgres" else backend
    source_type = DATA_SOURCE_TYPES.get(backend)
    if source_type is None:
        supported = ", ".join(sorted(DATA_SOURCE_TYPES))
        raise DataSourceConfigError(f"Database type {backend!r} is not supported yet. Supported: {supported}.")
    return source_type(
        settings.url,
        schema=settings.schema,
        allowed_tables=settings.allowed_tables,
        max_rows=settings.max_rows,
        timeout_seconds=settings.timeout_seconds,
    )
