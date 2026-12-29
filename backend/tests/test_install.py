"""The install package (install/): its settings, its jobs. packages/test_install.sh installs it for real."""

import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_DIR / "backend" / "scripts"))

from run_daily import next_time  # noqa: E402

from app.config import Settings  # noqa: E402

COMPOSE = (REPO_DIR / "install" / "compose.yml").read_text(encoding="utf-8")
TEMPLATE = (REPO_DIR / "install" / "settings.env.example").read_text(encoding="utf-8")
FROM_THE_PACKAGE = {"APP_IMAGE", "DB_IMAGE", "HOST_USER"}  # package.env and analytics.sh give these


def test_the_template_has_every_setting_and_no_other():
    used = set(re.findall(r"\$\{(\w+)", COMPOSE)) - FROM_THE_PACKAGE
    offered = set(re.findall(r"^(?:# )?([A-Z][A-Z0-9_]+)=", TEMPLATE, re.MULTILINE))
    assert used == offered


def test_the_template_holds_no_secret():
    for name in ("GEMINI_API_KEY", "SETUP_CODE", "DB_ADMIN_PASSWORD", "ANALYTICS_DB_PASSWORD", "APP_DB_PASSWORD"):
        assert re.search(rf"^{name}=$", TEMPLATE, re.MULTILINE), name


def test_the_application_knows_its_settings():
    """A name in compose.yml that the application does not read would be ignored without a word."""
    block = COMPOSE.split("x-app-environment:")[1].split("\nservices:")[0]
    names = {name.lower() for name in re.findall(r"^  ([A-Z_]+):", block, re.MULTILINE)}
    assert names - {"tz", "https_proxy", "no_proxy"} <= set(Settings.model_fields)


def test_the_time_of_the_next_run():
    at = dt.time(3, 0)
    assert next_time(dt.datetime(2026, 12, 31, 2, 59), at) == dt.datetime(2026, 12, 31, 3, 0)
    assert next_time(dt.datetime(2026, 12, 31, 3, 0), at) == dt.datetime(2027, 1, 1, 3, 0)


def test_a_wrong_time_ends_the_job():
    script = REPO_DIR / "backend" / "scripts" / "run_daily.py"
    for arguments in ([], ["25:00", "true"], ["03:00"]):
        done = subprocess.run([sys.executable, script, *arguments], capture_output=True, text=True, timeout=30)
        assert done.returncode == 2 and "Usage" in done.stderr


def test_the_documents_name_real_commands_files_and_settings():
    commands = set(re.findall(r"^  ([a-z-]+)\)", (REPO_DIR / "install" / "analytics.sh").read_text(encoding="utf-8"), re.MULTILINE))
    documents = [REPO_DIR / "install" / "README.md", *(REPO_DIR / "install" / "documents").glob("*.md")]
    assert len(documents) == 4
    for document in documents:
        text = document.read_text(encoding="utf-8")
        assert set(re.findall(r"analytics\.sh ([a-z-]+)", text)) <= commands, document.name
        for link in re.findall(r"\]\((?!https?:)([^)#]+)", text):
            assert (document.parent / link).is_file(), f"{document.name}: {link}"
        settings = set(re.findall(r"`([A-Z]+(?:_[A-Z]+)+)[=`]", text))
        assert settings <= set(re.findall(r"^(?:# )?([A-Z][A-Z0-9_]+)=", TEMPLATE, re.MULTILINE)), document.name
