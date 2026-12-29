"""Create the right DataSource from configuration.

The database type is read from the URL scheme (postgresql://, oracle://, ...).
Supporting a new database means writing its DataSource subclass and adding one
line to DATA_SOURCE_TYPES, here or in a module of the package (modules/oracle);
agents and the API do not change.
"""

import importlib.util
from functools import cache

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.modules import ModuleInfo, installed_modules

from .base import DataSource
from .config import DataSourceSettings
from .errors import DataSourceConfigError
from .postgres import PostgresDataSource

DATA_SOURCE_TYPES: dict[str, type[DataSource]] = {
    "postgresql": PostgresDataSource,  # also matches postgres:// and postgresql+psycopg://
}


@cache
def data_source_types() -> dict[str, type[DataSource]]:
    """What this package can read: PostgreSQL, and the databases of its modules."""
    types = dict(DATA_SOURCE_TYPES)
    for module in installed_modules():
        if module.data_sources:
            types |= _load(module)
    return types


def _load(module: ModuleInfo) -> dict[str, type[DataSource]]:
    path = module.path / module.data_sources
    spec = importlib.util.spec_from_file_location(f"modules_{module.name}_{path.stem}", path)
    source = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source)
    return source.DATA_SOURCE_TYPES


def create_data_source(settings: DataSourceSettings) -> DataSource:
    try:
        backend = make_url(settings.url).get_backend_name()
    except ArgumentError:
        raise DataSourceConfigError("The analytics database URL is not a valid connection URL.") from None
    backend = "postgresql" if backend == "postgres" else backend
    source_type = data_source_types().get(backend)
    if source_type is None:
        supported = ", ".join(sorted(data_source_types()))
        raise DataSourceConfigError(f"Database type {backend!r} is not supported yet. Supported: {supported}.")
    return source_type(
        settings.url,
        schema=settings.schema,
        allowed_tables=settings.allowed_tables,
        personal_columns=settings.personal_columns,
        max_rows=settings.max_rows,
        timeout_seconds=settings.timeout_seconds,
    )
