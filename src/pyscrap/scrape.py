"""Run one scrape: pick the transport, read the target, build the response."""

import asyncio
import functools
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any, TypedDict
from urllib.parse import quote, urlsplit

from fastapi.responses import JSONResponse, Response

from . import cloudflare, fetch, proxies, requestlog
from .config import settings
from .db import Database
from .extract import RuleError, extract
from .params import ScrapeParams
from .redact import redact

log = logging.getLogger("pyscrap")


# A scraped page must not run script on the origin of this server.
SANDBOX = {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"}

# extract_rules runs in these threads, so a slow XPath does not stop the event loop.
# A thread cannot be killed: past the deadline the request ends, but the XPath runs on.
_extract_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pyscrap-extract")


def error_response(status: int, message: str) -> JSONResponse:
    headers = {"Spb-cost": "0", **SANDBOX}
    return JSONResponse({"message": message}, status_code=status, headers=headers)


@dataclass(frozen=True)
class Outcome:
    response: Response
    answered: bool  # the target sent an answer, with any status. Only then usage counts.
    kind: str  # one of the kind words in fetch.py
    transport: str  # http, chromium, or camoufox
    error: str | None = None


def _failed(status: int, message: str, kind: str, transport: str) -> Outcome:
    message = redact(message) or ""  # The text can hold the URL of a redirect hop.
    return Outcome(error_response(status, message), False, kind, transport, message)


def _answered(response: Response, transport: str, error: str | None = None) -> Outcome:
    kind = fetch.OK if response.status_code < 400 else fetch.TARGET_ERROR
    return Outcome(response, True, kind, transport, error)


async def run_scrape(
    p: ScrapeParams,
    headers: dict[str, str],
    key_label: str,
    key_id: int | None = None,
    *,
    database: Database | None,
) -> Outcome:
    """Fetch the target of checked params. `headers` go to the target.

    `database` holds the proxy pool. None means no pool, so the fetch is direct.

    The finally queues one log row on every exit, also on a cancel.
    """
    started = time.monotonic()
    host = urlsplit(p.url).hostname or ""
    proxy = None
    # Only a cancel keeps this outcome. 499 is the status for a request the client closed.
    transport = _transport(p, host, proxy)
    outcome = _failed(499, "The request was cancelled", fetch.TARGET_ERROR, transport)
    try:
        try:
            if database is not None:
                proxy = await proxies.pick(
                    database, premium=p.premium_proxy, country=p.country_code
                )
        except proxies.PoolError as exc:
            outcome = _failed(exc.status, str(exc), fetch.PROXY_ERROR, transport)
            return outcome
        transport = _transport(p, host, proxy)
        outcome = replace(outcome, transport=transport)
        outcome = await _scrape(p, headers, proxy)
    except Exception as exc:  # noqa: BLE001 - an unexpected error is a 500 with a log line
        message = f"pyscrap failed: {type(exc).__name__}: {exc}"
        message = proxy.hide(message) if proxy else message
        # No traceback: its text can hold a secret that redact() cannot reach.
        log.error("unexpected error js=%s transport=%s %s", p.render_js, transport, redact(message))
        outcome = _failed(500, message, fetch.TARGET_ERROR, transport)
    finally:
        requestlog.put(
            {
                "key_id": key_id,
                "key_label": key_label,
                "url": p.url,
                "render_js": int(p.render_js),
                "transport": outcome.transport,
                "proxy_id": proxy.id if proxy else None,
                "status": outcome.response.status_code,
                "kind": outcome.kind,
                "duration_ms": round((time.monotonic() - started) * 1000),
                "bytes": len(outcome.response.body) if outcome.answered else 0,
                "error": outcome.error,
            }
        )
    return outcome


class _PageOptions(TypedDict):
    wait_for: str | None
    wait_ms: int
    block_resources: bool
    proxy: fetch.Proxy | None


def _transport(p: ScrapeParams, host: str, proxy: fetch.Proxy | None) -> str:
    if not p.render_js:
        return "http"
    return "camoufox" if cloudflare.is_stealth_host(host, proxy) else "chromium"


async def _scrape(p: ScrapeParams, headers: dict[str, str], proxy: fetch.Proxy | None) -> Outcome:
    host = urlsplit(p.url).hostname or ""

    timeout = settings().timeout
    if p.timeout is not None:
        timeout = min(timeout, p.timeout)

    started = time.monotonic()
    deadline = started + timeout
    page_options: _PageOptions = {
        "wait_for": p.wait_for,
        "wait_ms": p.wait_ms,
        "block_resources": p.block_resources,
        "proxy": proxy,
    }
    transport = _transport(p, host, proxy)
    try:
        await fetch.wait_turn(host, deadline)
        if transport == "http":
            result = await cloudflare.fetch_plain(
                p.url, host, headers, timeout, proxy, deadline=deadline
            )
        elif transport == "camoufox":
            result = await cloudflare.browse(p.url, headers, deadline, **page_options)
        else:
            result = await fetch.fetch_browser(p.url, headers, deadline, **page_options)
            if cloudflare.is_challenge(result):
                log.info("challenge host=%s, opening Camoufox", host)
                cloudflare.mark_stealth_host(host, proxy)
                transport = "camoufox"
                result = await cloudflare.browse(p.url, headers, deadline, **page_options)
    except (fetch.ForbiddenTarget, fetch.FetchError) as exc:
        return _fetch_failed(exc, p, host, timeout, transport)

    log.info(
        "host=%s js=%s status=%s bytes=%s %.1fs",
        host,
        p.render_js,
        result.status,
        len(result.content),
        time.monotonic() - started,
    )

    out_headers = {
        # A header must be ASCII. "%" is safe, so an encoded %XX stays as it is.
        "Spb-resolved-url": quote(result.url, safe=":/?#[]@!$&'()*+,;=%~"),
        "Spb-initial-status-code": str(result.initial_status),
        "Spb-cost": "0",
        **SANDBOX,
    }

    if p.rules is not None and 200 <= result.status < 300:
        if result.text is None:
            message = "extract_rules needs a text response, and the target sent binary data"
            return _answered(error_response(400, message), transport, message)
        try:
            data = await fetch.until(deadline, _extract_in_pool, result.text, p.rules, result.url)
        except RuleError as exc:
            return _answered(error_response(400, str(exc)), transport, str(exc))
        except fetch.FetchError:
            # The target sent its answer, so the request counts.
            message = f"The target did not answer in {timeout:g} s"
            failed = error_response(500, message)
            return Outcome(
                failed, answered=True, kind=fetch.TIMEOUT, transport=transport, error=message
            )
        return _answered(JSONResponse(data, result.status, headers=out_headers), transport)

    response = Response(
        content=result.content,
        status_code=result.status,
        media_type=result.content_type or "application/octet-stream",
        headers=out_headers,
    )
    return _answered(response, transport)


def _fetch_failed(
    exc: fetch.ForbiddenTarget | fetch.FetchError,
    p: ScrapeParams,
    host: str,
    timeout: float,
    transport: str,
) -> Outcome:
    """Give the status and the message for a target that could not be read."""
    if isinstance(exc, fetch.ForbiddenTarget):
        return _failed(400, str(exc), fetch.BLOCKED, transport)
    if isinstance(exc, fetch.BadSelector):
        return _failed(400, str(exc), fetch.TARGET_ERROR, transport)
    log.warning("fetch failed host=%s js=%s error=%s", host, p.render_js, redact(str(exc)))
    via = f" through the proxy {exc.via}" if exc.via else ""
    message = f"The target could not be read{via}: {exc}"
    if exc.kind == fetch.TIMEOUT:
        message = f"The target did not answer in {timeout:g} s{via}"
    if exc.kind == fetch.CHALLENGE:
        message = "The Cloudflare challenge did not finish"
    return _failed(500, message, exc.kind, transport)


def _extract_in_pool(text: str, rules: Any, base_url: str) -> asyncio.Future[dict[str, Any]]:
    job = functools.partial(extract, text, rules, base_url=base_url)
    return asyncio.get_running_loop().run_in_executor(_extract_pool, job)
