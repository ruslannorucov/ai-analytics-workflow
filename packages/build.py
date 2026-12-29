"""Put the backend of one package together: the core plus the modules of its list.

    python packages/build.py bank /tmp/bank        # packages/bank.toml
    python packages/build.py commercial /tmp/live

The target folder gets what backend/ is in the image, and nothing else: a module that is not
on the list is not copied, so its code, migrations and data are not in the package. The
Dockerfile runs this script; it needs only the Python standard library.
"""

import argparse
import re
import shutil
import sys
import tomllib
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
PACKAGES_DIR = REPO_DIR / "packages"

#: What every package has, relative to backend/. A list of what goes in, not of what stays out:
#: tests, evaluations, developer scripts and new files stay out until somebody adds them here.
CORE = (
    "app",
    "db",
    "requirements.txt",
    "scripts/check_connections.py",
    "scripts/check_data_sources.py",
    "scripts/check_database_urls.py",
    "scripts/check_model.py",
    "scripts/db_common.py",
    "scripts/is_healthy.py",
    "scripts/refresh_dashboards.py",
    "scripts/run_daily.py",
    "scripts/setup_database.py",
    "scripts/setup_modules.py",
    "scripts/verify_database.py",
)
IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc", ".env*", ".pytest_cache")


class PackageError(Exception):
    """The package list or the target folder cannot be used."""


def package_names() -> list[str]:
    return sorted(path.stem for path in PACKAGES_DIR.glob("*.toml"))


def read_modules(package: str) -> list[str]:
    """The modules on the list of this package."""
    if package not in package_names():
        raise PackageError(f"Unknown package {package!r}. There are: {', '.join(package_names())}.")
    data = tomllib.loads((PACKAGES_DIR / f"{package}.toml").read_text(encoding="utf-8"))
    modules = data.pop("modules", None)
    if data or not isinstance(modules, list):
        raise PackageError(f"packages/{package}.toml must hold one list, modules, and nothing else.")
    for name in modules:
        if not (isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_]*", name)):
            raise PackageError(f"packages/{package}.toml: {name!r} is not a module name.")
    return modules


def build(package: str, target: Path, backend: Path = REPO_DIR / "backend") -> list[str]:
    """Copy the package into `target`, a new or empty folder. Returns its modules."""
    modules = read_modules(package)
    if target.exists() and any(target.iterdir()):
        raise PackageError(f"{target} is not empty.")
    for name in (*CORE, *(f"modules/{module}" for module in modules)):
        source, copy = backend / name, target / name
        if name.startswith("modules/") and not (source / "module.toml").is_file():
            raise PackageError(f"Module {name} of package {package!r} has no module.toml.")
        copy.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, copy, ignore=IGNORED)
        else:
            shutil.copy2(source, copy)
    # What the image installs: the Python packages of the core and of these modules.
    extra = [target / "modules" / module / "requirements.txt" for module in modules]
    with (target / "requirements.txt").open("a", encoding="utf-8") as requirements:
        for file in filter(Path.is_file, extra):
            requirements.write(f"\n# Module {file.parent.name}\n{file.read_text(encoding='utf-8')}")
    return modules


def main() -> int:
    parser = argparse.ArgumentParser(description="Put the backend of one package together.")
    parser.add_argument("package", help=" or ".join(package_names()))
    parser.add_argument("target", type=Path, help="a new or empty folder")
    args = parser.parse_args()
    try:
        modules = build(args.package, args.target)
    except PackageError as exc:
        print(f"[FAIL] {exc}")
        return 1
    print(f"[ OK ] package {args.package} in {args.target}: core{''.join(f' + {name}' for name in modules)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
