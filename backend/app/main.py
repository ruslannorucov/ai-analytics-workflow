"""FastAPI application: the entry point of the backend.

Run it from backend/:
    uvicorn app.main:app --reload

then open http://127.0.0.1:8000/docs for the interactive API documentation.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.config import Settings, get_settings
from app.datasource import create_data_source
from app.history import RunRepository
from app.logging_config import configure_logging

from .api import health, runs, workflow
from .api.errors import register_error_handlers

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application. Tests pass their own settings; uvicorn uses the environment."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Startup: read the configuration and create the shared objects once.
        # No database connection is opened yet: connections open on first use,
        # so the API starts even when a database is down (GET /health reports it).
        app_settings = settings or get_settings()
        configure_logging(app_settings.log_level)
        app.state.settings = app_settings
        app.state.data_source = create_data_source(app_settings.data_source)
        app.state.run_repository = RunRepository(app_settings.app_database_url.get_secret_value())
        logger.info("AI Analytics Workflow API %s started (default model %s)", __version__, app_settings.llm_model)
        yield
        # Shutdown: release the connection pools.
        app.state.run_repository.close()
        app.state.data_source.close()
        logger.info("API stopped")

    app = FastAPI(
        title="AI Analytics Workflow API",
        version=__version__,
        description="Submit an analytical question and follow the AI agents that answer it.",
        lifespan=lifespan,
    )
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(workflow.router)
    app.include_router(runs.router)
    return app


app = create_app()
