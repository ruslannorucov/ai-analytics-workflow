"""Data Source Layer: the only way agents reach a database.

    from app.config import get_settings
    from app.datasource import create_data_source

    with create_data_source(get_settings().data_source_settings("sales")) as source:
        schema = source.get_schema()              # approved views + descriptions
        result = source.execute_query("SELECT ...")  # guarded, read-only, limited
"""

from .base import ColumnInfo, DataSource, QueryResult, SchemaInfo, TableInfo
from .config import DataSourceSettings
from .errors import (
    DataSourceConfigError,
    DataSourceConnectionError,
    DataSourceError,
    QueryExecutionError,
    QueryRejectedError,
    QueryTimeoutError,
)
from .factory import create_data_source
from .sql_guard import GuardedQuery, SqlGuard

__all__ = [
    "ColumnInfo",
    "DataSource",
    "DataSourceConfigError",
    "DataSourceConnectionError",
    "DataSourceError",
    "DataSourceSettings",
    "GuardedQuery",
    "QueryExecutionError",
    "QueryRejectedError",
    "QueryResult",
    "QueryTimeoutError",
    "SchemaInfo",
    "SqlGuard",
    "TableInfo",
    "create_data_source",
]
