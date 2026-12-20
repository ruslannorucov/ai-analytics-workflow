"""GET /health: is the API up, and can it reach both databases?"""

import logging

from fastapi import APIRouter, Response

from app import __version__
from app.datasource import DataSourceError
from app.history import RunHistoryError

from .deps import DataSourceDep, RunRepositoryDep
from .schemas import CheckResult, HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health(response: Response, data_source: DataSourceDep, runs: RunRepositoryDep) -> HealthResponse:
    """Status 200 when everything works, 503 when a database cannot be reached."""
    checks = {
        "analytics_database": _check_analytics(data_source),
        "run_history_database": _check_history(runs),
    }
    healthy = all(check.status == "ok" for check in checks.values())
    if not healthy:
        response.status_code = 503
    return HealthResponse(status="ok" if healthy else "degraded", version=__version__, checks=checks)


def _check_analytics(data_source: DataSourceDep) -> CheckResult:
    try:
        # A real round trip through the guard and the read-only role, not just a ping.
        data_source.execute_query("SELECT 1 AS ok")
        views = len(data_source.get_schema().tables)
    except DataSourceError as exc:
        logger.warning("Health check: analytics database: %s", exc)
        return CheckResult(status="error", detail="not reachable")  # the driver's message names hosts
    return CheckResult(status="ok", detail=f"{views} approved views")


def _check_history(runs: RunRepositoryDep) -> CheckResult:
    try:
        runs.ping()
    except RunHistoryError as exc:
        logger.warning("Health check: run history database: %s", exc)
        return CheckResult(status="error", detail="not reachable")
    return CheckResult(status="ok", detail="app schema reachable")
