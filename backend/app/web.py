"""Serve the web interface and the API from one address (Phase 7).

In development the Vite dev server shows the interface and forwards /api/... to
FastAPI, removing the /api prefix. In production there is no Vite server: FastAPI
does both jobs itself, so the browser talks to one origin (no CORS) and the
hosting runs one service.

- ApiPrefixMiddleware removes a leading /api from the request path, exactly like
  the Vite proxy, so /api/runs reaches the /runs route. Routes stay reachable
  without the prefix too (tests, curl, /docs).
- mount_frontend serves the built interface (frontend/dist, made by `npm run build`)
  for every path that is not an API route. Without a build nothing is mounted.
"""

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

API_PREFIX = "/api"
FRONTEND_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"


class ApiPrefixMiddleware:
    """Treat /api/<path> as /<path>, the same rewrite the Vite dev proxy does."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = scope["path"]
            if path == API_PREFIX or path.startswith(API_PREFIX + "/"):
                scope = dict(scope)
                scope["path"] = path[len(API_PREFIX):] or "/"
                scope["raw_path"] = scope["path"].encode("utf-8")
        await self.app(scope, receive, send)


def mount_frontend(app: FastAPI, dist_dir: Path = FRONTEND_DIST_DIR) -> bool:
    """Serve the built interface at /, after every API route. Returns whether it was mounted."""
    if not (dist_dir / "index.html").is_file():
        return False
    # html=True: "/" returns index.html. Mounted last, so API routes always win.
    app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
    logger.info("Serving the web interface from %s", dist_dir)
    return True
