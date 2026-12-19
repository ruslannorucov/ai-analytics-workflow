"""FastAPI dependencies: how an endpoint gets the shared objects it needs.

The objects are created once at startup (see app/main.py, lifespan) and kept on
app.state. Endpoints ask for them with Depends(...) instead of creating their own,
and tests can swap them with app.dependency_overrides.
"""

from typing import Annotated

from fastapi import Depends, Request

from app.config import Settings
from app.datasource import DataSource
from app.history import RunRepository
from app.workflow.executor import RunExecutor


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_data_source(request: Request) -> DataSource:
    return request.app.state.data_source


def get_run_repository(request: Request) -> RunRepository:
    return request.app.state.run_repository


def get_run_executor(request: Request) -> RunExecutor:
    return request.app.state.run_executor


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DataSourceDep = Annotated[DataSource, Depends(get_data_source)]
RunRepositoryDep = Annotated[RunRepository, Depends(get_run_repository)]
RunExecutorDep = Annotated[RunExecutor, Depends(get_run_executor)]
