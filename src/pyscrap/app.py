"""An HTTP API with the same contract as the ScrapingBee HTML API.

A client of the ScrapingBee HTML API changes only the base URL and the key.
See README.md.
"""

import hmac
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import Response

from . import cloudflare, config, fetch
from .config import Settings
from .params import ParamError, parse_scrape_params
from .scrape import error_response, run_scrape

router = APIRouter()


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await fetch.close_browser()
    await cloudflare.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. With no settings, each request reads the settings of the environment."""
    app = FastAPI(
        title="pyscrap", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    app.include_router(router)
    return app


def _authorized(request: Request) -> bool:
    # The official client sends the key as a Bearer token. The api_key param wins.
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    key = request.query_params.get("api_key") or (token if scheme.lower() == "bearer" else "")
    keys = (request.app.state.settings or config.settings()).api_keys
    return bool(key) and any(hmac.compare_digest(key, k) for k in keys)


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/v1")
@router.get("/api/v1/")
async def scrape(request: Request) -> Response:
    params = request.query_params
    if not _authorized(request):
        return error_response(401, "Invalid api_key")

    try:
        p = parse_scrape_params(params)
    except ParamError as exc:
        return error_response(400, str(exc))

    # ScrapingBee forwards a header named Spb-X to the target as X.
    headers: dict[str, str] = {}
    if p.forward_headers:
        headers = {
            name[4:]: value
            for name, value in request.headers.items()
            if name.lower().startswith("spb-")
        }
    return await run_scrape(p, headers)


# uvicorn serves this app: `pyscrap.app:app`.
app = create_app()
