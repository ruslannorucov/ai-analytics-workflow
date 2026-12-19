"""Check the three database connection URLs before anything connects (Phase 7).

Usage (from the backend/ folder):
    python scripts/check_database_urls.py

Reads DATABASE_ADMIN_URL, ANALYTICS_DATABASE_URL and APP_DATABASE_URL from the
environment (or backend/.env) and checks their shape only: it opens no connection.
Catches the usual copy-paste mistakes early, with a clear message, instead of a
driver error halfway through the setup:

- a password placeholder such as [YOUR-PASSWORD] left in the URL
- Supabase's direct connection (db.<ref>.supabase.co), which is IPv6-only and
  unreachable from GitHub Actions and most free hosts: use the Session pooler
- the pooler's transaction mode (port 6543) instead of session mode (5432)
- user names or project refs that do not match across the three URLs
- weak or reused passwords for the application roles

Never prints passwords or full URLs. Exit code 0 only if every check passes.
"""

import os
import re
import sys
from collections.abc import Mapping

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from db_common import load_env

ADMIN_VAR = "DATABASE_ADMIN_URL"
# Application role URLs and the database role each one must log in as.
ROLE_VARS = {"ANALYTICS_DATABASE_URL": "analytics_reader", "APP_DATABASE_URL": "app_writer"}
ALL_VARS = [ADMIN_VAR, *ROLE_VARS]

PLACEHOLDER = re.compile(r"YOUR-PASSWORD|\[|\]|<|>", re.IGNORECASE)
ROLE_PASSWORD = re.compile(r"[A-Za-z0-9]+")
MIN_ROLE_PASSWORD_LENGTH = 16
SESSION_POOLER_PORT = 5432


def check_urls(env: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """Return (ok lines, problems). Messages never contain passwords."""
    oks: list[str] = []
    problems: list[str] = []
    parsed = {}

    for var in ALL_VARS:
        raw = (env.get(var) or "").strip()
        if not raw:
            problems.append(f"{var} is not set")
            continue
        if PLACEHOLDER.search(raw):
            problems.append(f"{var} still contains a placeholder such as [YOUR-PASSWORD]: put the real password in")
            continue
        try:
            url = make_url(raw)
        except ArgumentError:
            problems.append(
                f"{var} is not a valid connection URL (a password with characters like @ # / : must be "
                "percent-encoded; letters and digits are safest)"
            )
            continue
        if not url.drivername.startswith("postgresql"):
            problems.append(f"{var} must start with postgresql://")
            continue
        if not (url.host and url.username and url.password and url.database):
            problems.append(f"{var} must contain a user name, a password, a host and a database name")
            continue
        parsed[var] = url

    for var, url in parsed.items():
        host = url.host.lower()
        if host.startswith("db.") and host.endswith(".supabase.co"):
            problems.append(
                f"{var} uses Supabase's direct connection, which is IPv6-only and not reachable from "
                "GitHub Actions or most free hosts. In Supabase: Connect > Session pooler, copy that URL"
            )
        if host.endswith("pooler.supabase.com") and (url.port or SESSION_POOLER_PORT) != SESSION_POOLER_PORT:
            problems.append(
                f"{var} uses port {url.port} (the pooler's transaction mode). Use the Session pooler, port 5432"
            )

    _check_users(parsed, problems)
    _check_role_passwords(parsed, problems)

    if not problems:
        for var, url in parsed.items():
            role = url.username.split(".", 1)[0]
            oks.append(f"{var}: role {role} at {url.host}:{url.port or SESSION_POOLER_PORT}/{url.database}")
    return oks, problems


def _check_users(parsed: dict, problems: list[str]) -> None:
    """Role names, and on Supabase's pooler the same project ref and host in every URL."""
    expected = {ADMIN_VAR: None, **ROLE_VARS}
    refs: dict[str, str] = {}
    for var, url in parsed.items():
        role, _, ref = url.username.partition(".")
        if expected[var] and role != expected[var]:
            problems.append(f"{var} must log in as {expected[var]} (found {role})")
        if url.host.lower().endswith("pooler.supabase.com"):
            if not ref:
                problems.append(f"{var}: on the Supabase pooler the user name is {role}.<project-ref>")
            else:
                refs[var] = ref
    if len(set(refs.values())) > 1:
        problems.append("the project ref after the dot in the user names differs between the URLs")
    hosts = {url.host.lower() for url in parsed.values()}
    if len(parsed) == len(ALL_VARS) and len(hosts) > 1:
        problems.append("the three URLs point to different hosts; use the same Session pooler host in all three")


def _check_role_passwords(parsed: dict, problems: list[str]) -> None:
    passwords = {}
    for var in ROLE_VARS:
        if var not in parsed:
            continue
        password = parsed[var].password
        if not ROLE_PASSWORD.fullmatch(password) or len(password) < MIN_ROLE_PASSWORD_LENGTH:
            problems.append(
                f"{var}: choose a password of at least {MIN_ROLE_PASSWORD_LENGTH} characters, letters and digits only"
            )
        passwords[var] = password
    admin = parsed.get(ADMIN_VAR)
    values = list(passwords.values()) + ([admin.password] if admin else [])
    if len(values) != len(set(values)):
        problems.append("every role needs its own password; two of the URLs use the same one")


def main() -> int:
    load_env()
    oks, problems = check_urls(os.environ)
    for line in oks:
        print(f"[ OK ] {line}")
    for line in problems:
        print(f"[FAIL] {line}")
    if problems:
        print(f"{len(problems)} problem(s) found. Fix the values (GitHub Secrets or backend/.env) and run again.")
        return 1
    print("All database URLs look right.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
