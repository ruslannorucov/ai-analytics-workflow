"""Load the dataset templates and give each dataset its own Data Source.

    catalog = DatasetCatalog.from_settings(settings)
    catalog.ids                       # ["restaurant", "ecommerce"]
    template = catalog.get("restaurant")
    source = catalog.data_source("restaurant")   # read-only, schema restaurant_analytics

Every dataset uses the same read-only connection (ANALYTICS_DATABASE_URL) with
its own schema, so the SQL guard of a run lets the agents read only that
dataset's views. A future multi-company version gives each dataset its own
stored connection here; the agents do not change.
"""

import logging
import threading
import tomllib
from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import ValidationError

from app.datasource import DataSource, DataSourceSettings, create_data_source

from .model import DatasetTemplate

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

#: Creates the Data Source of one dataset (tests pass their own).
SourceFactory = Callable[[DatasetTemplate], DataSource]


class DatasetError(Exception):
    """A template is invalid, or a dataset is unknown."""


class UnknownDatasetError(DatasetError):
    pass


def load_template(path: Path) -> DatasetTemplate:
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
        template = DatasetTemplate.model_validate(data)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise DatasetError(f"Cannot read dataset template {path.name}: {exc}") from None
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors(include_url=False))
        raise DatasetError(f"Invalid dataset template {path.name}: {problems}") from None
    if template.id != path.stem:
        raise DatasetError(f"Dataset template {path.name} has id {template.id!r}; the file must be {template.id}.toml")
    return template


def load_templates(directory: Path = TEMPLATES_DIR, enabled: Iterable[str] | None = None) -> list[DatasetTemplate]:
    """The templates in `directory`, in the order of `enabled` (all files, by name, when None)."""
    available = {path.stem: path for path in sorted(directory.glob("*.toml"))}
    wanted = list(enabled) if enabled else sorted(available)
    unknown = [name for name in wanted if name not in available]
    if unknown:
        raise UnknownDatasetError(
            f"Unknown dataset(s): {', '.join(unknown)}. Available: {', '.join(sorted(available)) or 'none'}."
        )
    return [load_template(available[name]) for name in wanted]


class DatasetCatalog:
    """The datasets this server offers, with one lazily created Data Source each."""

    def __init__(self, templates: list[DatasetTemplate], source_factory: SourceFactory, default: str | None = None):
        if not templates:
            raise DatasetError("No datasets are configured.")
        self._templates = {template.id: template for template in templates}
        if len(self._templates) != len(templates):
            raise DatasetError("Two dataset templates have the same id.")
        self.default_id = default or templates[0].id
        if self.default_id not in self._templates:
            raise UnknownDatasetError(
                f"DEFAULT_DATASET {self.default_id!r} is not one of the datasets: {', '.join(self._templates)}."
            )
        self._factory = source_factory
        self._sources: dict[str, DataSource] = {}
        self._lock = threading.Lock()  # runs start in several threads

    @classmethod
    def from_settings(cls, settings) -> "DatasetCatalog":
        """The datasets of DATASETS, on ANALYTICS_DATABASE_URL.

        DATASETS empty: every bundled template, the default dataset first.
        """
        templates = load_templates(enabled=settings.datasets or None)
        if not settings.datasets:
            templates.sort(key=lambda t: t.id != settings.default_dataset)  # stable: the rest by name
        return cls(templates, lambda t: create_data_source(settings.data_source_settings(t)),
                   default=settings.default_dataset)

    @property
    def ids(self) -> list[str]:
        return list(self._templates)

    @property
    def templates(self) -> list[DatasetTemplate]:
        return list(self._templates.values())

    def get(self, dataset_id: str) -> DatasetTemplate:
        try:
            return self._templates[dataset_id]
        except KeyError:
            raise UnknownDatasetError(
                f"Unknown dataset {dataset_id!r}. Available: {', '.join(self._templates)}."
            ) from None

    def data_source(self, dataset_id: str) -> DataSource:
        template = self.get(dataset_id)
        with self._lock:
            source = self._sources.get(dataset_id)
            if source is None:
                source = self._sources[dataset_id] = self._factory(template)
                logger.info("Data source for dataset %s (schema %s) created", dataset_id, template.schema_name)
        return source

    def close(self) -> None:
        with self._lock:
            sources, self._sources = list(self._sources.values()), {}
        for source in sources:
            source.close()


def data_source_settings_for(template: DatasetTemplate, url: str, *, max_rows: int, timeout_seconds: int
                             ) -> DataSourceSettings:
    return DataSourceSettings(url=url, schema=template.schema_name, allowed_tables=template.allowed_views,
                              max_rows=max_rows, timeout_seconds=timeout_seconds)
