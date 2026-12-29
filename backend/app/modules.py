"""The modules of this package: optional parts next to the core, one folder each.

    modules/<name>/module.toml    what it is, and its default dataset
    modules/<name>/datasets/      dataset templates (app/datasets)
    modules/<name>/migrations/    its own tables, views and grants (scripts/setup_database.py)
    modules/<name>/source.py      data sources of another database, named by `data_sources` in module.toml:
                                  DATA_SOURCE_TYPES = {"oracle": OracleDataSource} (app/datasource/factory.py)
    modules/<name>/requirements.txt  the Python packages that only it needs (packages/build.py)
    modules/<name>/scripts/       its own commands; `setup` in module.toml names the one that an
                                  installation runs at every start (scripts/setup_modules.py)

What is on disk is what is installed: a package is built with only its modules
(packages/build.py), so a server cannot offer, or be configured to offer, a module it was
not given. The core never imports a module.
"""

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"
MODULE_FILE = "module.toml"


class ModuleError(Exception):
    """A module's description cannot be read."""


class ModuleInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str  # the folder
    path: Path
    description: str
    default_dataset: str | None = None  # used when DEFAULT_DATASET is not set
    setup: str | None = Field(default=None, pattern=r"^scripts/[a-z0-9_]+\.py$")  # loads its data

    data_sources: str | None = Field(default=None, pattern=r"^[a-z0-9_]+\.py$")  # databases it can read

    @property
    def datasets_dir(self) -> Path:
        return self.path / "datasets"


def installed_modules(directory: Path = MODULES_DIR) -> list[ModuleInfo]:
    """The modules of this package, by name; none in a package that is only the core."""
    return [_read(file) for file in sorted(directory.glob(f"*/{MODULE_FILE}"))]


def _read(file: Path) -> ModuleInfo:
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
        return ModuleInfo(name=file.parent.name, path=file.parent, **data)
    except (OSError, TypeError, tomllib.TOMLDecodeError, ValidationError) as exc:
        raise ModuleError(f"Cannot read modules/{file.parent.name}/{MODULE_FILE}: {exc}") from None
