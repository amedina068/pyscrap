"""Run one scrape: pick the transport, read the target, build the response."""

import logging
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse, Response

from . import cloudflare, fetch
from .config import settings
from .extract import RuleError, extract
from .params import ScrapeParams

log = logging.getLogger("pyscrap")


# A scraped page must not run script on the origin of this server.
SANDBOX = {"Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"}


def error_response(status: int, message: str) -> JSONResponse:
    headers = {"Spb-cost": "0", **SANDBOX}
    return JSONResponse({"message": message}, status_code=status, headers=headers)


@dataclass(frozen=True)
class Outcome:
    response: Response
    answered: bool  # the target sent an answer, with any status. Only then usage counts.


def _failed(status: int, message: str) -> Outcome:
    return Outcome(error_response(status, message), answered=False)


async def run_scrape(p: ScrapeParams, headers: dict[str, str]) -> Outcome:
    """Fetch the target of checked params. `headers` go to the target."""
    host = urlsplit(p.url).hostname or ""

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
        if not p.render_js:
            result = await cloudflare.fetch_plain(p.url, host, headers, timeout)
        elif cloudflare.is_stealth_host(host):
            result = await cloudflare.browse(p.url, headers, timeout, **page_options)
        else:
            result = await fetch.fetch_browser(p.url, headers, timeout, **page_options)
            if cloudflare.is_challenge(result):
                log.info("challenge host=%s, opening Camoufox", host)
                cloudflare.mark_stealth_host(host)
                result = await cloudflare.browse(p.url, headers, timeout, **page_options)
    except fetch.ForbiddenTarget as exc:
        return _failed(400, str(exc))
    except fetch.FetchError as exc:
        log.warning("fetch failed host=%s js=%s error=%s", host, p.render_js, exc)
        if exc.kind == "timeout":
            return _failed(500, f"The target did not answer in {timeout:g} s")
        if exc.kind == "challenge":
            return _failed(500, "The Cloudflare challenge did not finish")
        return _failed(500, f"The target could not be read: {exc}")
    except Exception as exc:
        log.exception("unexpected error host=%s js=%s", host, p.render_js)
        return _failed(500, f"pyscrap failed: {type(exc).__name__}: {exc}")

    log.info(
        "host=%s js=%s status=%s bytes=%s %.1fs",
        host,
        p.render_js,
        result.status,
        len(result.content),
        time.monotonic() - started,
    )

    out_headers = {
        "Spb-resolved-url": result.url,
        "Spb-initial-status-code": str(result.status),
        "Spb-cost": "0",
        **SANDBOX,
    }

    if p.rules is not None and 200 <= result.status < 300:
        if result.text is None:
            message = "extract_rules needs a text response, and the target sent binary data"
            return Outcome(error_response(400, message), answered=True)
        try:
            data = extract(result.text, p.rules, base_url=result.url)
        except RuleError as exc:
            return Outcome(error_response(400, str(exc)), answered=True)
        return Outcome(JSONResponse(data, result.status, headers=out_headers), answered=True)

    response = Response(
        content=result.content,
        status_code=result.status,
        media_type=result.content_type or "application/octet-stream",
        headers=out_headers,
    )
    return Outcome(response, answered=True)
