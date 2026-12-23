"""Serve the web interface and the API from one address (Phase 7).

In development the Vite dev server shows the interface and forwards /api/... to
FastAPI, removing the /api prefix. In production there is no Vite server: FastAPI
does both jobs itself, so the browser talks to one origin (no CORS) and the
hosting runs one service.

- ApiPrefixMiddleware removes a leading /api from the request path, exactly like
  the Vite proxy, so /api/runs reaches the /runs route. Routes stay reachable
  without the prefix too (tests, curl, /docs).
- SecurityHeadersMiddleware tells the browser what a page may do (docs/logins.md).
- mount_frontend serves the built interface (frontend/dist, made by `npm run build`)
  for every path that is not an API route. Without a build nothing is mounted.
"""

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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


class SecurityHeadersMiddleware:
    """Headers with which the browser protects the page, on every answer.

    Content-Security-Policy: scripts, styles, fonts and requests only from this address, so text
    that slips into a page cannot run as a script or send data elsewhere; and no other website
    may show the platform in a frame. The page of /docs loads its script from a CDN and is left out.
    """

    CONTENT_POLICY = "; ".join([
        "default-src 'self'",
        "img-src 'self' data: blob:",  # charts as PNG, icons in the CSS
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])
    API_DOCS = ("/docs", "/redoc")

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        documentation = scope["path"].removeprefix(API_PREFIX).startswith(self.API_DOCS)
        secure = scope["scheme"] == "https"

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = "frame-ancestors 'none'" if documentation else self.CONTENT_POLICY
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "same-origin"
                headers["Cross-Origin-Opener-Policy"] = "same-origin"
                if secure:  # for a year the browser asks this address only over https
                    headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            await send(message)

        await self.app(scope, receive, send_with_headers)


def mount_frontend(app: FastAPI, dist_dir: Path = FRONTEND_DIST_DIR) -> bool:
    """Serve the built interface at /, after every API route. Returns whether it was mounted."""
    if not (dist_dir / "index.html").is_file():
        return False
    # html=True: "/" returns index.html. Mounted last, so API routes always win.
    app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
    logger.info("Serving the web interface from %s", dist_dir)
    return True
