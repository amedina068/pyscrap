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


def error_response(status: int, message: str) -> JSONResponse:
    return JSONResponse({"message": message}, status_code=status, headers={"Spb-cost": "0"})


async def run_scrape(p: ScrapeParams, headers: dict[str, str]) -> Response:
    """Fetch the target of checked params. `headers` go to the target."""
    url, rules, render_js = p.url, p.rules, p.render_js
    host = urlsplit(url).hostname or ""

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
        return error_response(400, str(exc))
    except fetch.FetchError as exc:
        log.warning("fetch failed host=%s js=%s error=%s", host, render_js, exc)
        if exc.kind == "timeout":
            return error_response(500, f"The target did not answer in {timeout:g} s")
        if exc.kind == "challenge":
            return error_response(500, "The Cloudflare challenge did not finish")
        return error_response(500, f"The target could not be read: {exc}")
    except Exception as exc:
        log.exception("unexpected error host=%s js=%s", host, render_js)
        return error_response(500, f"pyscrap failed: {type(exc).__name__}: {exc}")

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
            return error_response(
                400, "extract_rules needs a text response, and the target sent binary data"
            )
        try:
            data = extract(result.text, rules, base_url=result.url)
        except RuleError as exc:
            return error_response(400, str(exc))
        return JSONResponse(data, status_code=result.status, headers=out_headers)

    return Response(
        content=result.content,
        status_code=result.status,
        media_type=result.content_type or "application/octet-stream",
        headers=out_headers,
    )
