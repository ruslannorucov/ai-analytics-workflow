"""Refresh every dashboard: today's numbers, then the short insights (M1, dashboard step 4).

Usage (from the backend/ folder):
    python scripts/refresh_dashboards.py                # numbers and insights
    python scripts/refresh_dashboards.py --no-insights  # numbers only, no AI call

The daily job (.github/workflows/daily-refresh.yml) runs it after the new data is there. It works
directly on the databases, so the web service does not have to be awake. The numbers need no AI:
the stored SQL runs again through the Data Source Layer. The insights are one LLM call per
dashboard, only when its numbers changed; without an API key they are left to the page, which
writes them when somebody opens it.

It writes one entry about itself into the activity log, and removes the entries that are older
than AUDIT_KEEP_MONTHS, when that is set.

Exit code 1 when a card could not be refreshed, so that GitHub reports it. The card keeps its
older numbers and says why. A missing insight is no failure.
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.audit import PLATFORM, AuditRepository, Outcome  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.dashboards import DashboardRefresher  # noqa: E402
from app.datasets import DatasetCatalog  # noqa: E402
from app.history import Dashboard, RunRepository  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from app.teams import Team, TeamRepository, working_for  # noqa: E402


def _dashboards_of(team: Team, repository: RunRepository) -> list[Dashboard]:
    with working_for(team.scope):
        return repository.list_dashboards()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-insights", action="store_true", help="refresh the numbers only")
    args = parser.parse_args()

    settings = load_settings()
    configure_logging("WARNING", "text")
    logging.getLogger("app.dashboards").setLevel(logging.INFO)
    insights = not args.no_insights and settings.gemini_api_key is not None
    if not insights:
        print("Insights are not written (switched off, or GEMINI_API_KEY is not set).")

    repository = RunRepository(settings.app_database_url.get_secret_value())
    datasets = DatasetCatalog.from_settings(settings)
    datasets.attach_uploads(repository, max_rows=settings.sql_max_rows, timeout_seconds=settings.sql_timeout_seconds)
    refresher = DashboardRefresher(settings, repository, datasets)
    log = AuditRepository(repository.transaction)
    problems = 0
    try:
        # With the rows and the data sources of its own team, like the page (app/teams).
        boards = [(board, team.scope) for team in TeamRepository(repository.transaction).all()
                  for board in _dashboards_of(team, repository)]
        # All numbers first: they matter more, and need no AI that could be busy or out of quota.
        for board, scope in boards:
            try:
                with working_for(scope):
                    failed = refresher.refresh(board.id, force=True)
            except Exception:  # one dashboard must not stop the others
                logging.exception("Dashboard %s failed", board.id)
                failed = 1
            problems += failed
            # No titles and no error texts: the log of a public repository is public.
            print(f"[{'FAIL' if failed else ' OK '}] dashboard {board.id}: {board.card_count} cards"
                  + (f", {failed} not refreshed" if failed else ""))
        for board, scope in boards if insights else []:
            with working_for(scope):
                error = refresher.write_insights(board.id, force=True)
            if error:  # the next call would fail in the same way; the pages ask again when they are opened
                print(f"[SKIP] insights, from dashboard {board.id} on: {error}")
                break
        if boards:
            log.add(action="dashboards.refreshed", user_name=PLATFORM,
                    outcome=Outcome.FAILED if problems else Outcome.DONE,
                    details={"dashboards": len(boards)} | ({"cards_not_refreshed": problems} if problems else {}))
        if settings.audit_keep_months:
            print(f"[ OK ] activity log: {log.prune(settings.audit_keep_months)} old entries removed")
    finally:
        repository.close()
        datasets.close()
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
