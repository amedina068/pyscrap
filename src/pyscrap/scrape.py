"""Run one scrape: pick the transport, read the target, build the response."""

import logging
import time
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


async def run_scrape(p: ScrapeParams, headers: dict[str, str]) -> Response:
    """Fetch the target of checked params. `headers` go to the target."""
    host = urlsplit(p.url).hostname or ""

    timeout = settings().timeout
    if p.timeout is not None:
        timeout = min(timeout, p.timeout)

    started = time.monotonic()
    # One deadline for the whole request, also when Chromium falls back to Camoufox.
    deadline = started + timeout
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
            result = await cloudflare.browse(p.url, headers, deadline, **page_options)
        else:
            result = await fetch.fetch_browser(p.url, headers, deadline, **page_options)
            if cloudflare.is_challenge(result):
                log.info("challenge host=%s, opening Camoufox", host)
                cloudflare.mark_stealth_host(host)
                result = await cloudflare.browse(p.url, headers, deadline, **page_options)
    except fetch.ForbiddenTarget as exc:
        return error_response(400, str(exc))
    except fetch.FetchError as exc:
        log.warning("fetch failed host=%s js=%s error=%s", host, p.render_js, exc)
        if exc.kind == "timeout":
            return error_response(500, f"The target did not answer in {timeout:g} s")
        if exc.kind == "challenge":
            return error_response(500, "The Cloudflare challenge did not finish")
        return error_response(500, f"The target could not be read: {exc}")
    except Exception as exc:
        log.exception("unexpected error host=%s js=%s", host, p.render_js)
        return error_response(500, f"pyscrap failed: {type(exc).__name__}: {exc}")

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
            return error_response(
                400, "extract_rules needs a text response, and the target sent binary data"
            )
        try:
            data = extract(result.text, p.rules, base_url=result.url)
        except RuleError as exc:
            return error_response(400, str(exc))
        return JSONResponse(data, status_code=result.status, headers=out_headers)

    return Response(
        content=result.content,
        status_code=result.status,
        media_type=result.content_type or "application/octet-stream",
        headers=out_headers,
    )
