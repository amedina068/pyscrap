"""An HTTP API with the same contract as the ScrapingBee HTML API.

A client of the ScrapingBee HTML API changes only the base URL and the key.
See README.md.
"""

import hmac
import logging
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from . import cloudflare, fetch
from .config import settings
from .extract import RuleError, extract
from .params import ParamError, parse_scrape_params

log = logging.getLogger("pyscrap")


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await fetch.close_browser()
    await cloudflare.close()


app = FastAPI(title="pyscrap", lifespan=lifespan, docs_url=None, redoc_url=None)


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"message": message}, status_code=status, headers={"Spb-cost": "0"})


def _authorized(key: str | None) -> bool:
    keys = settings().api_keys
    return bool(key) and any(hmac.compare_digest(key, k) for k in keys)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1")
@app.get("/api/v1/")
async def scrape(request: Request) -> Response:
    params = request.query_params
    if not _authorized(params.get("api_key")):
        return _error(401, "Invalid api_key")

    try:
        p = parse_scrape_params(params)
    except ParamError as exc:
        return _error(400, str(exc))
    url, rules, render_js = p.url, p.rules, p.render_js
    host = urlsplit(url).hostname or ""

    # ScrapingBee forwards a header named Spb-X to the target as X.
    headers: dict[str, str] = {}
    if p.forward_headers:
        headers = {
            name[4:]: value
            for name, value in request.headers.items()
            if name.lower().startswith("spb-")
        }

    timeout = settings().timeout
    if p.timeout is not None:
        timeout = min(timeout, p.timeout)

    started = time.monotonic()
    await fetch.wait_turn(host)
    page_options = {
        "wait_for": p.wait_for,
        "wait_ms": p.wait_ms,
        "block_resources": p.block_resources,
    }
    try:
        if not render_js:
            result = await cloudflare.fetch_plain(url, host, headers, timeout)
        elif cloudflare.is_stealth_host(host):
            result = await cloudflare.browse(url, headers, timeout, **page_options)
        else:
            result = await fetch.fetch_browser(url, headers, timeout, **page_options)
            if cloudflare.is_challenge(result):
                log.info("challenge host=%s, opening Camoufox", host)
                cloudflare.mark_stealth_host(host)
                result = await cloudflare.browse(url, headers, timeout, **page_options)
    except fetch.ForbiddenTarget as exc:
        return _error(400, str(exc))
    except fetch.FetchError as exc:
        log.warning("fetch failed host=%s js=%s error=%s", host, render_js, exc)
        return _error(500, f"The target could not be read: {exc}")
    except Exception as exc:
        log.exception("unexpected error host=%s js=%s", host, render_js)
        return _error(500, f"pyscrap failed: {type(exc).__name__}: {exc}")

    log.info(
        "host=%s js=%s status=%s bytes=%s %.1fs",
        host,
        render_js,
        result.status,
        len(result.content),
        time.monotonic() - started,
    )

    out_headers = {
        "Spb-resolved-url": result.url,
        "Spb-initial-status-code": str(result.status),
        "Spb-cost": "0",
    }

    if rules is not None and 200 <= result.status < 300:
        if result.text is None:
            return _error(
                400, "extract_rules needs a text response, and the target sent binary data"
            )
        try:
            data = extract(result.text, rules, base_url=result.url)
        except RuleError as exc:
            return _error(400, str(exc))
        return JSONResponse(data, status_code=result.status, headers=out_headers)

    return Response(
        content=result.content,
        status_code=result.status,
        media_type=result.content_type or "application/octet-stream",
        headers=out_headers,
    )
