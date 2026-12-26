"""The packages of docs/packages.md: what is in each, and a bank package that is installed and used.

The last test sets up a database of its own on the test server, from the files of the bank
package only. It needs DATABASE_ADMIN_URL on this machine.
"""

import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg
import pytest
from sqlalchemy.engine import make_url

REPO_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_DIR / "packages"))
sys.path.insert(0, str(REPO_DIR / "backend" / "scripts"))

import build as packages  # noqa: E402
import setup_modules  # noqa: E402
from db_common import ROLE_URL_VARS, libpq_url, migration_files  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.datasets import DatasetCatalog, UnknownDatasetError  # noqa: E402
from app.modules import ModuleError, installed_modules  # noqa: E402

URLS = {"analytics_database_url": "postgresql://a:b@h/d", "app_database_url": "postgresql://a:b@h/d"}
DEMO_WORDS = re.compile(r"olist|ecommerce|e-commerce|restaurant|bistro|khatai|sabail|baku|\bdemos?\b", re.IGNORECASE)
#: Applied migrations are never changed, so these keep their words: comments, and in 009 the old
#: default, which 027 removes. Everything else in the bank package is free of the demos.
OLD_MIGRATIONS = {"009_run_dataset.sql", "026_users.sql"}


@pytest.fixture(scope="module")
def bank(tmp_path_factory) -> Path:
    target = tmp_path_factory.mktemp("bank")
    assert packages.build("bank", target) == ["oracle"]
    return target


# -- what is in a package ---------------------------------------------------------------


def test_the_bank_package_has_no_demos(bank):
    assert {path.name for path in bank.iterdir()} == {"app", "db", "scripts", "modules", "requirements.txt"}
    assert [module.name for module in installed_modules(bank / "modules")] == ["oracle"]
    files = [path for path in bank.rglob("*")
             if path.is_file() and path.name not in OLD_MIGRATIONS and path.suffix not in (".ttf", ".txt")]
    found = [f"{path.relative_to(bank)}: {line.strip()}" for path in files
             for line in (path.name, *path.read_text(encoding="utf-8").splitlines()) if DEMO_WORDS.search(line)]
    assert found == []


def test_a_package_installs_what_its_modules_need(bank, tmp_path):
    packages.build("commercial", tmp_path)
    core = (REPO_DIR / "backend" / "requirements.txt").read_text(encoding="utf-8")
    assert (tmp_path / "requirements.txt").read_text(encoding="utf-8") == core
    assert "\noracledb" in (bank / "requirements.txt").read_text(encoding="utf-8")


def test_the_commercial_package_has_the_demos(tmp_path):
    assert packages.build("commercial", tmp_path) == ["demos"]
    assert [module.name for module in installed_modules(tmp_path / "modules")] == ["demos"]
    # The live database gets no trial data: only the numbers of the core and the demos, in the order in which the live database got them.
    assert [int(path.name[:3]) for path in migration_files(tmp_path)] == [*range(1, 28), 30, 32]


def test_the_trial_package_is_the_bank_package_with_a_fictional_bank(bank, tmp_path):
    assert packages.build("bank-trial", tmp_path) == ["oracle", "trial_bank"]
    _, module = installed_modules(tmp_path / "modules")
    assert module.default_dataset == "bank" and (module.path / module.setup).is_file()
    assert [path.name for path in migration_files(tmp_path) if path not in tmp_path.glob("db/**/*")] == [
        "028_trial_bank_tables.sql", "029_trial_bank_views.sql", "031_trial_bank_personal_columns.sql"]

    def files(folder):
        return {str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()}

    assert files(bank) == {name for name in files(tmp_path) if not name.startswith("modules/trial_bank/")}


def test_the_live_database_is_set_up_from_the_commercial_package():
    """The repository holds every module; a workflow that ran from it would give the live database all of them."""
    for name in ("setup-database.yml", "daily-refresh.yml"):
        text = (REPO_DIR / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert "run: python packages/build.py commercial live/backend" in text, name
        assert "working-directory: live/backend" in text and "working-directory: backend" not in text, name


def test_modules_load_their_own_data(tmp_path, capfd):
    def module(name, setup, code):
        (tmp_path / name / "scripts").mkdir(parents=True)
        (tmp_path / name / "module.toml").write_text(f'description = "x"\n{setup}')
        (tmp_path / name / "scripts" / "load.py").write_text(code)

    assert setup_modules.main(tmp_path) == 0  # a package without modules
    module("a", "", "raise SystemExit('must not run')")
    module("b", 'setup = "scripts/load.py"', "print('loaded b')")
    assert setup_modules.main(tmp_path) == 0
    module("c", 'setup = "scripts/load.py"', "raise SystemExit(3)")
    assert setup_modules.main(tmp_path) == 1
    out = capfd.readouterr().out
    assert out.count("loaded b") == 2 and "[FAIL] module c: scripts/load.py ended with code 3" in out
    module("d", 'setup = "../c/scripts/load.py"', "")
    with pytest.raises(ModuleError, match="modules/d/module.toml"):
        setup_modules.main(tmp_path)


def test_developer_files_stay_out(bank, tmp_path):
    packages.build("commercial", tmp_path)
    for package in (bank, tmp_path):
        assert not (package / "tests").exists() and not (package / "evals").exists()
        assert not list(package.rglob(".env*")) and not list(package.rglob("__pycache__"))


def test_a_wrong_package_is_refused(tmp_path):
    with pytest.raises(packages.PackageError, match="Unknown package 'bnak'"):
        packages.build("bnak", tmp_path / "new")
    (tmp_path / "file").touch()
    with pytest.raises(packages.PackageError, match="is not empty"):
        packages.build("bank", tmp_path)


def test_a_missing_module_stops_the_build(tmp_path, monkeypatch):
    lists = tmp_path / "lists"
    lists.mkdir()
    (lists / "other.toml").write_text('modules = ["oracle_soon"]')
    (lists / "typo.toml").write_text('modules = []\nmodule = ["demos"]')
    (lists / "outside.toml").write_text('modules = ["../tests"]')
    monkeypatch.setattr(packages, "PACKAGES_DIR", lists)
    for name, reason in {"other": "has no module.toml", "typo": "nothing else", "outside": "not a module name"}.items():
        with pytest.raises(packages.PackageError, match=reason):
            packages.build(name, tmp_path / name)


# -- modules and their datasets ---------------------------------------------------------


def test_two_migrations_cannot_share_a_number(tmp_path):
    for name in ("db/migrations/001_core.sql", "modules/a/migrations/002_a.sql", "modules/b/migrations/002_b.sql"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).touch()
    with pytest.raises(SystemExit, match="have the same number"):
        migration_files(tmp_path)
    (tmp_path / "modules/b/migrations/002_b.sql").unlink()
    assert [path.name for path in migration_files(tmp_path)] == ["001_core.sql", "002_a.sql"]


def test_a_broken_module_is_named(tmp_path):
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "module.toml").write_text('default_dataset = "x"')  # no description
    with pytest.raises(ModuleError, match="modules/broken/module.toml"):
        installed_modules(tmp_path)


def test_the_default_dataset_comes_from_the_module(monkeypatch):
    for name in ("DATASETS", "DEFAULT_DATASET"):
        monkeypatch.delenv(name, raising=False)

    def catalog(**settings):
        return DatasetCatalog.from_settings(load_settings(_env_file=None, **URLS, **settings))

    assert catalog().ids == ["restaurant", "bank", "ecommerce"] and catalog().default_id == "restaurant"
    assert catalog(default_dataset="ecommerce").ids == ["ecommerce", "bank", "restaurant"]
    assert catalog(datasets="ecommerce").default_id == "ecommerce"  # the module's default is not offered
    with pytest.raises(UnknownDatasetError, match="DEFAULT_DATASET 'restaurant'"):
        catalog(datasets="ecommerce", default_dataset="restaurant")


def test_a_catalog_without_datasets():
    catalog = DatasetCatalog([], lambda t: None)
    assert (catalog.ids, catalog.default_id) == ([], None)
    with pytest.raises(UnknownDatasetError, match="No data source was chosen"):
        catalog.choose(None)
    with pytest.raises(UnknownDatasetError, match="Available: none"):
        catalog.choose("restaurant")
    with pytest.raises(UnknownDatasetError, match="DEFAULT_DATASET 'sales'"):
        DatasetCatalog([], lambda t: None, default="sales")


# -- a new installation of the bank package ---------------------------------------------


@pytest.fixture
def new_database():
    """The environment of an installation on an empty database, which is dropped afterwards."""
    variables = ["DATABASE_ADMIN_URL", *ROLE_URL_VARS.values()]
    if not all(os.environ.get(name) for name in variables):
        pytest.skip("the database URLs are not set")
    admin = make_url(os.environ["DATABASE_ADMIN_URL"])
    if admin.host not in ("localhost", "127.0.0.1"):
        pytest.skip("creates a database: only on this machine")
    name = "bank_package_test"
    with psycopg.connect(libpq_url(os.environ["DATABASE_ADMIN_URL"]), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")
        urls = {v: make_url(os.environ[v]).set(database=name).render_as_string(hide_password=False) for v in variables}
        # Nothing of this machine's own configuration: the package must start with only this.
        yield {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "SETUP_CODE": "a-long-setup-code", **urls}
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def test_a_bank_installs_and_uses_its_package(bank, new_database):
    def run(script):
        done = subprocess.run([sys.executable, script], cwd=bank, env=new_database, capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    assert "030_audit_log.sql applied" in run("scripts/setup_database.py")
    assert "FAIL" not in run("scripts/verify_database.py")
    assert "already applied" in run("scripts/setup_database.py")  # an update runs it again
    with psycopg.connect(libpq_url(new_database["DATABASE_ADMIN_URL"])) as conn:
        schemas = {row[0] for row in conn.execute(
            "SELECT nspname FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'")}
        default, comment = conn.execute(
            "SELECT (SELECT column_default FROM information_schema.columns WHERE table_schema = 'app' "
            "AND table_name = 'runs' AND column_name = 'dataset'), col_description('app.runs'::regclass, attnum) "
            "FROM pg_attribute WHERE attrelid = 'app.runs'::regclass AND attname = 'dataset'").fetchone()
    assert schemas == {"app", "public"}
    assert default is None and not DEMO_WORDS.search(comment)

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)], cwd=bank,
                              env=new_database, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=30) as client:
            _use(client, server)
    finally:
        server.terminate()
        server.wait(timeout=30)


def _use(client: httpx.Client, server: subprocess.Popen) -> None:
    """The first steps of the first person: the owner account, a file, an analysis about it."""
    for _ in range(120):
        assert server.poll() is None, "the server stopped"
        try:
            health = client.get("/health")
            break
        except httpx.ConnectError:
            time.sleep(0.25)
    assert health.status_code == 200 and list(health.json()["checks"]) == ["run_history_database"]
    assert client.get("/datasets").status_code == 401
    owner = {"code": "a-long-setup-code", "email": "it@bank.example", "name": "IT", "password": "a long enough password"}
    assert client.post("/auth/setup", json=owner).status_code == 201
    assert client.get("/datasets").json() == {"default": None, "items": []}

    refused = client.post("/analyses", json={"brief": "Which branch has the most overdue loans?"})
    assert refused.status_code == 422 and "No data source was chosen" in refused.text
    assert client.post("/analyses", json={"brief": "Why?", "dataset": "restaurant"}).status_code == 422

    file = b"branch,overdue\nNorth,12\nSouth,7\nWest,9\n"
    upload = client.post("/uploads", params={"filename": "loans.csv"}, content=file)
    assert upload.status_code == 201, upload.text
    started = client.post("/analyses", json={"brief": "Which branch has the most overdue loans?",
                                             "dataset": upload.json()["id"]})
    assert started.status_code == 201, started.text
