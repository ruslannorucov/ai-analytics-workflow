"""FastAPI application: the entry point of the backend.

Run it from backend/:
    uvicorn app.main:app --reload

then open http://127.0.0.1:8000/docs for the interactive API documentation.
After `npm run build` in frontend/, http://127.0.0.1:8000 also serves the web
interface, as in production (see app/web.py).
"""

import datetime as dt
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from app import __version__
from app.audit import ActivityLog, AuditRepository
from app.auth import AuthService, UserRepository
from app.config import Settings, get_settings
from app.dashboards import DashboardBuilder, DashboardFilters, DashboardService
from app.datasets import DatasetCatalog
from app.history import RunHistoryError, RunRepository
from app.logging_config import configure_logging
from app.personal_data import PersonalDataCheck
from app.teams import TeamRepository, every_team, working_for
from app.workflow.checkpoints import close_checkpointer, create_postgres_checkpointer
from app.workflow.executor import RunExecutor
from app.workflow.runner import WorkflowRunner

from .api import (
    analyses,
    audit,
    auth,
    capability_gaps,
    dashboards,
    datasets,
    events,
    health,
    reports,
    runs,
    teams,
    uploads,
    users,
    workflow,
)
from .api.deps import RECORDED, enter_team, forbid_cross_site, require_owner, require_viewer
from .api.errors import register_error_handlers
from .web import ApiPrefixMiddleware, SecurityHeadersMiddleware, mount_frontend

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application. Tests pass their own settings; uvicorn uses the environment."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Startup: read the configuration and create the shared objects once.
        # No database connection is opened yet: connections open on first use,
        # so the API starts even when a database is down (GET /health reports it).
        app_settings = settings or get_settings()
        configure_logging(app_settings.log_level, app_settings.log_format)
        app.state.settings = app_settings
        if not app_settings.api_docs:
            pages = {app.openapi_url, app.docs_url, app.swagger_ui_oauth2_redirect_url, app.redoc_url}
            app.router.routes[:] = [route for route in app.router.routes if getattr(route, "path", None) not in pages]
        # One Data Source per dataset template, all read-only (M1); none in a package without data.
        app.state.datasets = DatasetCatalog.from_settings(app_settings)
        app.state.run_repository = RunRepository(app_settings.app_database_url.get_secret_value())
        code = app_settings.setup_code
        app.state.auth = AuthService(UserRepository(app.state.run_repository.transaction),
                                     setup_code=code.get_secret_value() if code else None,
                                     session_idle=dt.timedelta(hours=app_settings.session_idle_hours),
                                     session_max=dt.timedelta(hours=app_settings.session_max_hours))
        app.state.teams = TeamRepository(app.state.run_repository.transaction)
        app.state.activity = ActivityLog(AuditRepository(app.state.run_repository.transaction))
        if app_settings.access_mode == "open":
            logger.warning("ACCESS_MODE=open: everybody who reaches this server may do everything")
        # Uploaded Excel/CSV files are datasets too, read with DuckDB (M1 Excel Agent).
        app.state.datasets.attach_uploads(app.state.run_repository, max_rows=app_settings.sql_max_rows,
                                          timeout_seconds=app_settings.sql_timeout_seconds)
        app.state.personal_data = PersonalDataCheck(app.state.datasets)
        app.state.dashboards = DashboardService(app.state.run_repository, app.state.datasets)
        app.state.dashboard_filters = DashboardFilters(app.state.dashboards, app.state.datasets)
        # Paused runs are saved in PostgreSQL, so they survive a restart (M0).
        checkpointer = create_postgres_checkpointer(
            app_settings.app_database_url.get_secret_value(), max_connections=app_settings.max_concurrent_runs + 1
        )
        runner = WorkflowRunner(app_settings, app.state.datasets, app.state.run_repository,
                                checkpointer=checkpointer)
        _recover_interrupted_runs(runner)
        executor = app.state.run_executor = RunExecutor(runner, max_workers=app_settings.max_concurrent_runs)
        # A dashboard built from a brief waits for its analyses: it hears of every run that ends.
        app.state.dashboard_builder = DashboardBuilder(
            app_settings, app.state.run_repository, app.state.dashboards, app.state.datasets,
            start_run=executor.start, cancel_run=executor.cancel)
        executor.on_finished = app.state.dashboard_builder.run_finished
        executor.submit(_continue_dashboards, app.state.dashboard_builder, app.state.teams)
        logger.info("AI Analytics Workflow API %s started (default model %s)", __version__, app_settings.llm_model)
        yield
        # Shutdown: stop taking runs, then release the connection pools.
        app.state.run_executor.shutdown()
        app.state.dashboard_filters.close()
        close_checkpointer(checkpointer)
        app.state.run_repository.close()
        app.state.datasets.close()
        logger.info("API stopped")

    app = FastAPI(
        title="AI Analytics Workflow API",
        version=__version__,
        description="Submit an analytical question and follow the AI agents that answer it.",
        lifespan=lifespan,
        dependencies=[Depends(forbid_cross_site)],
    )
    register_error_handlers(app)
    app.include_router(health.router)  # open: the hosting and the monitor ask it
    app.include_router(auth.router, dependencies=[RECORDED])  # open: the login itself
    for module in (workflow, datasets, dashboards, analyses, runs, reports, events, capability_gaps, uploads):
        app.include_router(module.router, dependencies=[RECORDED, Depends(require_viewer), Depends(enter_team)])
    for module in (users, teams, audit):
        app.include_router(module.router, dependencies=[RECORDED, Depends(require_owner)])
    # One address for everything (Phase 7): /api/... reaches the routes above,
    # every other path is the built web interface, when there is one.
    app.add_middleware(ApiPrefixMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    mount_frontend(app)
    return app


def _recover_interrupted_runs(runner: WorkflowRunner) -> None:
    """Runs the previous process was executing cannot continue: mark them failed.
    Runs waiting for SQL approval keep waiting (their checkpoints are in PostgreSQL).

    Assumes one API process. The API still starts when the run history database
    is down; GET /health reports it.
    """
    try:
        with every_team():
            runner.recover_interrupted_runs()
    except RunHistoryError as exc:
        logger.warning("Could not check for interrupted runs: %s", exc)


def _continue_dashboards(builder: DashboardBuilder, teams: TeamRepository) -> None:
    try:
        for team in teams.all():
            with working_for(team.scope):
                builder.resume()
    except RunHistoryError as exc:
        logger.warning("Could not check for dashboards that were being built: %s", exc)


app = create_app()
