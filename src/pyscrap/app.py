"""An HTTP API with the same contract as the ScrapingBee HTML API.

A client of the ScrapingBee HTML API changes only the base URL and the key.
See README.md.
"""

import hmac
import json
import logging
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from . import cloudflare, fetch
from .config import settings
from .extract import RuleError, extract

log = logging.getLogger("pyscrap")

# This service reads these ScrapingBee parameters: api_key, url, render_js,
# wait, wait_for, extract_rules, forward_headers, block_resources, timeout.
# It ignores the others, so a caller that sends `premium_proxy` or
# `country_code` still works. This machine has a residential IP in Mexico,
# and the target sites tested on 2026-12-11 answered it without a proxy.


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await fetch.close_browser()
    await cloudflare.close()


app = FastAPI(title="pyscrap", lifespan=lifespan, docs_url=None, redoc_url=None)


def _flag(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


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

    url = params.get("url")
    if not url:
        return _error(400, "The url parameter is required")
    host = urlsplit(url).hostname or ""

    rules = None
    if params.get("extract_rules"):
        try:
            rules = json.loads(params["extract_rules"])
        except json.JSONDecodeError as exc:
            return _error(400, f"extract_rules is not valid JSON: {exc}")

    # ScrapingBee forwards a header named Spb-X to the target as X.
    headers: dict[str, str] = {}
    if _flag(params.get("forward_headers"), False):
        headers = {
            name[4:]: value
            for name, value in request.headers.items()
            if name.lower().startswith("spb-")
        }

    timeout = settings().timeout
    if params.get("timeout", "").isdigit():
        timeout = min(timeout, int(params["timeout"]) / 1000)

    # ScrapingBee renders JavaScript by default. Clients depend on that default.
    render_js = _flag(params.get("render_js"), True)
    started = time.monotonic()
    await fetch.wait_turn(host)
    page_options = {
        "wait_for": params.get("wait_for") or None,
        "wait_ms": min(int(params["wait"]), 35000) if params.get("wait", "").isdigit() else 0,
        "block_resources": _flag(params.get("block_resources"), True),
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
