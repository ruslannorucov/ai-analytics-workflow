"""Settings of one analytical data source.

A plain value object: the Data Source Layer does not read environment variables
itself. The application builds it from its settings (app/config.py, Settings.data_source_settings),
and a future multi-company version can build it from a stored connection instead.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DataSourceSettings:
    url: str = field(repr=False)  # contains the password: never printed or logged
    schema: str = "analytics"
    allowed_tables: list[str] | None = None  # None = every table/view the role can read in schema
    personal_columns: list[str] | None = None  # "view.column": hidden, no query can read them
    max_rows: int = 1000
    timeout_seconds: int = 30
