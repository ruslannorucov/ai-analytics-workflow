"""Turn known errors into clear HTTP responses.

Every error response has FastAPI's usual shape, {"detail": "..."}. Internal
details (stack traces, SQL, connection URLs) are logged, never sent to the client.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.datasource import DataSourceError
from app.history import RunHistoryError, RunHistoryUnavailableError, RunNotFoundError

logger = logging.getLogger(__name__)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RunNotFoundError)
    async def run_not_found(request: Request, exc: RunNotFoundError):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(RunHistoryUnavailableError)
    async def history_unavailable(request: Request, exc: RunHistoryUnavailableError):
        logger.error("%s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(status_code=503, content={"detail": "The run history database is not reachable."})

    @app.exception_handler(RunHistoryError)
    async def history_error(request: Request, exc: RunHistoryError):
        logger.error("%s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(status_code=500, content={"detail": "The run history could not be read or written."})

    @app.exception_handler(DataSourceError)
    async def data_source_error(request: Request, exc: DataSourceError):
        logger.error("%s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(status_code=503, content={"detail": "The analytics database is not available."})

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        logger.exception("Unexpected error in %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})
