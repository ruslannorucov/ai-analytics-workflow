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
import shutil
import tempfile
import threading
import tomllib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from app.datasource import DataSource, DataSourceSettings, create_data_source

from .model import DatasetTemplate

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

#: Creates the Data Source of one dataset (tests pass their own).
SourceFactory = Callable[[DatasetTemplate], DataSource]

FILE_PREFIX = "file_"  # ids of uploaded files (app.uploads)
OPEN_FILES = 20  # uploaded files kept open at once; past that the least recently used one is closed


class UploadStore(Protocol):
    """Where uploaded files are kept (RunRepository)."""

    def get_upload(self, upload_id: str): ...

    def get_upload_data(self, upload_id: str) -> bytes | None: ...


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
        self._uploads: UploadStore | None = None
        self._file_limits = {"max_rows": 1000, "timeout_seconds": 30}
        self._file_templates: dict[str, DatasetTemplate] = {}
        self._file_sources: OrderedDict[str, tuple[DataSource, str]] = OrderedDict()  # id -> (source, temp dir)

    def attach_uploads(self, store: UploadStore, *, max_rows: int = 1000, timeout_seconds: int = 30) -> None:
        """Offer uploaded files as datasets too (ids file_...): their tables are read with DuckDB."""
        self._uploads = store
        self._file_limits = {"max_rows": max_rows, "timeout_seconds": timeout_seconds}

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
        if dataset_id in self._templates:
            return self._templates[dataset_id]
        if dataset_id.startswith(FILE_PREFIX) and self._uploads is not None:
            return self._file_template(dataset_id)
        raise UnknownDatasetError(f"Unknown dataset {dataset_id!r}. Available: {', '.join(self._templates)}.")

    def name_of(self, dataset_id: str) -> str:
        """The name to show for a dataset that a stored result came from, also when it is gone."""
        try:
            return self.get(dataset_id).name
        except UnknownDatasetError:  # a removed upload or a dataset this server no longer offers
            return "Uploaded file (removed)" if dataset_id.startswith(FILE_PREFIX) else dataset_id

    def data_source(self, dataset_id: str) -> DataSource:
        template = self.get(dataset_id)
        if template.kind == "file":
            return self._file_source(template)
        with self._lock:
            source = self._sources.get(dataset_id)
            if source is None:
                source = self._sources[dataset_id] = self._factory(template)
                logger.info("Data source for dataset %s (schema %s) created", dataset_id, template.schema_name)
        return source

    def close(self) -> None:
        with self._lock:
            sources, self._sources = list(self._sources.values()), {}
            files, self._file_sources = list(self._file_sources.values()), OrderedDict()
        for source in sources:
            source.close()
        for source, directory in files:
            _close_file(source, directory)

    # -- uploaded files ------------------------------------------------------------------

    def forget(self, dataset_id: str) -> None:
        """An uploaded file was removed: drop its template and close its database."""
        with self._lock:
            self._file_templates.pop(dataset_id, None)
            entry = self._file_sources.pop(dataset_id, None)
        if entry:
            _close_file(*entry)

    def _file_template(self, dataset_id: str) -> DatasetTemplate:
        from app.uploads.template import template_for  # app.uploads builds on this package

        with self._lock:
            cached = self._file_templates.get(dataset_id)
        if cached is not None:
            return cached
        upload = self._uploads.get_upload(dataset_id)
        if upload is None:
            raise UnknownDatasetError(f"The uploaded file {dataset_id} does not exist or was removed.")
        template = template_for(upload)
        with self._lock:
            self._file_templates[dataset_id] = template
        return template

    def _file_source(self, template: DatasetTemplate) -> DataSource:
        """The file's DuckDB database, written to a temporary directory and opened read-only."""
        from app.datasource.duckdb import DuckDbDataSource
        from app.uploads.store import unpack

        with self._lock:
            if template.id in self._file_sources:
                self._file_sources.move_to_end(template.id)
                return self._file_sources[template.id][0]
        data = self._uploads.get_upload_data(template.id)
        if data is None:
            raise UnknownDatasetError(f"The uploaded file {template.id} does not exist or was removed.")
        directory = tempfile.mkdtemp(prefix=f"{template.id}-")
        try:
            source = DuckDbDataSource(unpack(data, directory), schema=template.schema_name, **self._file_limits)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        evicted = []
        with self._lock:
            if template.id in self._file_sources:  # another thread opened it meanwhile
                evicted.append((source, directory))
                source = self._file_sources[template.id][0]
            else:
                self._file_sources[template.id] = (source, directory)
                while len(self._file_sources) > OPEN_FILES:
                    evicted.append(self._file_sources.popitem(last=False)[1])
        for old, old_directory in evicted:
            _close_file(old, old_directory)
        logger.info("Uploaded file %s opened with DuckDB", template.id)
        return source


def data_source_settings_for(template: DatasetTemplate, url: str, *, max_rows: int, timeout_seconds: int
                             ) -> DataSourceSettings:
    return DataSourceSettings(url=url, schema=template.schema_name, allowed_tables=template.allowed_views,
                              max_rows=max_rows, timeout_seconds=timeout_seconds)


def _close_file(source: DataSource, directory: str) -> None:
    source.close()
    shutil.rmtree(directory, ignore_errors=True)
