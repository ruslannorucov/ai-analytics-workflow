"""FastAPI dependencies: how an endpoint gets the shared objects it needs.

The objects are created once at startup (see app/main.py, lifespan) and kept on
app.state. Endpoints ask for them with Depends(...) instead of creating their own,
and tests can swap them with app.dependency_overrides.
"""

import hmac
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status

from app.chat import AnalystChat
from app.config import Settings
from app.dashboards import DashboardBuilder, DashboardChat, DashboardFilters, DashboardRefresher, DashboardService
from app.datasets import DatasetCatalog
from app.history import RunRepository
from app.workflow.executor import RunExecutor


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_datasets(request: Request) -> DatasetCatalog:
    return request.app.state.datasets


def get_run_repository(request: Request) -> RunRepository:
    return request.app.state.run_repository


def get_run_executor(request: Request) -> RunExecutor:
    return request.app.state.run_executor


def get_dashboards(request: Request) -> DashboardService:
    return request.app.state.dashboards


def get_dashboard_filters(request: Request) -> DashboardFilters:
    return request.app.state.dashboard_filters


def get_dashboard_builder(request: Request) -> DashboardBuilder:
    return request.app.state.dashboard_builder


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DatasetsDep = Annotated[DatasetCatalog, Depends(get_datasets)]
RunRepositoryDep = Annotated[RunRepository, Depends(get_run_repository)]
RunExecutorDep = Annotated[RunExecutor, Depends(get_run_executor)]
DashboardsDep = Annotated[DashboardService, Depends(get_dashboards)]
DashboardFiltersDep = Annotated[DashboardFilters, Depends(get_dashboard_filters)]
DashboardBuilderDep = Annotated[DashboardBuilder, Depends(get_dashboard_builder)]


def get_analyst_chat(
    settings: SettingsDep, runs: RunRepositoryDep, datasets: DatasetsDep, executor: RunExecutorDep
) -> AnalystChat:
    """The analysis chat; a calculation it starts goes to the same background executor as every run."""
    return AnalystChat(settings, runs, datasets, start_run=executor.start, progress=executor.runner)


AnalystChatDep = Annotated[AnalystChat, Depends(get_analyst_chat)]


def get_dashboard_chat(
    settings: SettingsDep, runs: RunRepositoryDep, filters: DashboardFiltersDep, dashboards: DashboardsDep, datasets: DatasetsDep,
    executor: RunExecutorDep,
) -> DashboardChat:
    """The chat of the dashboards; an analysis it starts goes to the same background executor as every run."""
    return DashboardChat(settings, runs, dashboards, datasets, start_run=executor.start, filters=filters)


DashboardChatDep = Annotated[DashboardChat, Depends(get_dashboard_chat)]


def get_dashboard_refresher(settings: SettingsDep, runs: RunRepositoryDep, datasets: DatasetsDep) -> DashboardRefresher:
    return DashboardRefresher(settings, runs, datasets)


DashboardRefresherDep = Annotated[DashboardRefresher, Depends(get_dashboard_refresher)]


ACCESS_CODE_HEADER = "X-Access-Code"
AccessCode = Annotated[str | None, Header(include_in_schema=False)]


def require_access_code(settings: SettingsDep, x_access_code: AccessCode = None) -> None:
    """Guard for the actions that spend LLM tokens, when DEMO_ACCESS_CODE is set.

    Compared in constant time (hmac.compare_digest), so the answer time does not
    reveal how much of a guess was right.
    """
    expected = settings.demo_access_code
    if expected is None:
        return
    given = (x_access_code or "").encode("utf-8")
    if not hmac.compare_digest(given, expected.get_secret_value().encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This demo needs an access code to ask questions.",
        )
