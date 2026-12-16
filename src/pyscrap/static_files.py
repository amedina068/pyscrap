"""Serve the admin web app that Vite builds into src/pyscrap/static/."""

import logging
from pathlib import Path, PurePosixPath

from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Receive, Scope, Send

log = logging.getLogger("pyscrap")
STATIC_DIR = Path(__file__).parent / "static"
API_PREFIXES = ("/api/", "/admin/api/")
INDEX_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


class _Assets(StaticFiles):
    """The Vite assets. Their names contain a content hash, so they never change."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def mount(app: FastAPI) -> None:
    """Serve the build after all the routes. With no build, log a hint and serve the API only."""
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        log.warning(
            "The admin app is not built, so only the API is served. "
            "To build it, run: cd web && npm ci && npm run build"
        )
        return
    if (STATIC_DIR / "assets").is_dir():
        app.mount("/assets", _Assets(directory=STATIC_DIR / "assets"), name="assets")
    not_found = app.router.default

    # The router calls this only when no route matches the path. Thus a POST-only
    # route still answers 405 to a GET, and the API prefixes keep their JSON 404.
    async def fallback(scope: Scope, receive: Receive, send: Send) -> None:
        path = scope["path"]
        if (
            scope["type"] == "http"
            and scope["method"] == "GET"
            and not PurePosixPath(path).suffix
            and not (path.rstrip("/") + "/").startswith(API_PREFIXES)
        ):
            await FileResponse(index, headers=INDEX_HEADERS)(scope, receive, send)
        else:
            await not_found(scope, receive, send)

    app.router.default = fallback
