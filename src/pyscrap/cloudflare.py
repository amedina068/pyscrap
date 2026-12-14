"""Get past a Cloudflare challenge with Camoufox, then reuse the cookie.

Some targets show a Cloudflare managed challenge to a server. Chromium through
Playwright or patchright does not get past it. Camoufox (a modified Firefox)
does, in about 8 seconds.

The flow:

1. pyscrap fetches the page in the normal way.
2. If the answer is a challenge page, Camoufox opens the URL and waits until
   the challenge is gone.
3. pyscrap keeps the `cf_clearance` cookie and the user agent of Camoufox.
   Plain HTTP requests to the same domain send them, so the browser opens
   only one time for each cookie.
4. A host that showed a challenge goes direct to Camoufox for `render_js`
   requests for the next 6 hours.

Tested on 2026-12-11.
"""

import asyncio
import logging
import time
import warnings
from dataclasses import dataclass

from . import fetch
from .config import settings
from .egress import EgressProxy
from .fetch import (
    CHALLENGE,
    TIMEOUT,
    FetchError,
    Result,
    _guard_route,
    check_target,
    fetch_http,
    ms_left,
    page_steps,
    within,
    wrap_error,
)

log = logging.getLogger("pyscrap.cloudflare")

# Camoufox warns that its canvas noise looks like a privacy-hardened Firefox.
warnings.filterwarnings("ignore", message=".*Canvas and WebGL.*")

MARKERS = ("Just a moment", "cf-chl", "challenge-platform", "Attention Required! | Cloudflare")
STEALTH_HOURS = 6
DEFAULT_COOKIE_LIFE = 1800


def is_challenge(result: Result) -> bool:
    if result.status not in (403, 429, 503) or result.text is None:
        return False
    head = result.text[:50000]
    return any(marker in head for marker in MARKERS)


@dataclass
class Clearance:
    domain: str
    cookies: dict[str, str]
    user_agent: str
    expires: float

    def covers(self, host: str) -> bool:
        bare = self.domain.lstrip(".")
        return host == bare or host.endswith("." + bare)


_clearances: list[Clearance] = []
_stealth_until: dict[str, float] = {}
_solve_locks: dict[str, asyncio.Lock] = {}


def clearance_for(host: str) -> Clearance | None:
    now = time.time()
    _clearances[:] = [c for c in _clearances if c.expires > now]
    return next((c for c in _clearances if c.covers(host)), None)


def is_stealth_host(host: str) -> bool:
    return _stealth_until.get(host, 0) > time.time()


def mark_stealth_host(host: str) -> None:
    _stealth_until[host] = time.time() + STEALTH_HOURS * 3600


# --- Camoufox -------------------------------------------------------------------

_camoufox = None
_browser = None
_browser_lock = asyncio.Lock()
_slots: asyncio.Semaphore | None = None
_egress: EgressProxy | None = None


async def _get_browser():
    global _camoufox, _browser, _egress
    async with _browser_lock:
        if _browser is None or not _browser.is_connected():
            from camoufox.async_api import AsyncCamoufox

            # Playwright's service_workers option has no effect in Camoufox. WebRTC UDP
            # does not go through a proxy. These settings turn both off.
            prefs: dict[str, object] = {
                "dom.serviceWorkers.enabled": False,
                "media.peerconnection.enabled": False,
            }
            if not settings().allow_private:
                # All traffic goes through the egress proxy, loopback included.
                _egress = _egress or await EgressProxy.start()
                prefs |= _egress.firefox_prefs()
            _camoufox = AsyncCamoufox(headless=True, humanize=True, firefox_user_prefs=prefs)
            _browser = await _camoufox.__aenter__()
        return _browser


async def close() -> None:
    global _camoufox, _browser, _egress
    if _egress is not None:  # First, so an error in the browser close cannot leak it.
        await _egress.close()
    if _camoufox is not None:
        await _camoufox.__aexit__(None, None, None)
    _camoufox = _browser = _egress = None


async def browse(
    url: str,
    headers: dict[str, str],
    deadline: float,
    wait_for: str | None = None,
    wait_ms: int = 0,
    block_resources: bool = False,
    proxy: fetch.Proxy | None = None,
) -> Result:
    """Open the URL in Camoufox, pass the challenge, keep the cookie. Each step ends at `deadline`."""
    global _slots
    _slots = _slots or asyncio.Semaphore(settings().stealth_concurrency)
    await check_target(url, proxy)

    async with _slots:
        ms_left(deadline, CHALLENGE)
        browser = await _get_browser()
        extra = {"extra_http_headers": headers or None}
        if proxy:
            extra["proxy"] = proxy.playwright()
        page = await within(deadline, CHALLENGE, browser.new_page, **extra)
        context = page.context
        try:
            # The challenge loads its own scripts and styles, so resources
            # are blocked only after the challenge is gone.
            await context.route("**/*", lambda route: _guard_route(route, False, proxy))
            cleared = False
            try:
                response = await page.goto(
                    url, wait_until="domcontentloaded", timeout=ms_left(deadline, CHALLENGE)
                )
                await _wait_past_challenge(page, deadline)
                cleared = True
                if block_resources:
                    await context.unroute("**/*")
                    await context.route("**/*", lambda route: _guard_route(route, True, proxy))
                await page_steps(page, deadline, wait_for, wait_ms)
                html = await _content(page)
                user_agent = await _evaluate(page, "navigator.userAgent")
            except FetchError:
                raise
            except Exception as exc:
                # Until the challenge is gone, a timeout means the challenge did not finish.
                raise wrap_error(exc, TIMEOUT if cleared else CHALLENGE, proxy) from exc

            await _keep_cookies(context, url, user_agent)
            # After a challenge, `response` is the challenge page. The page
            # that the browser shows now has no status of its own, so it is 200.
            passed = not _looks_like_challenge(html)
            status = 200 if passed else (response.status if response else 403)
            return Result(
                status=status,
                url=page.url,
                content=html.encode(),
                content_type="text/html; charset=utf-8",
                text=html,
            )
        finally:
            await context.close()


async def _wait_past_challenge(page, deadline: float) -> None:
    # Check the title at least one time, also when the budget is spent.
    while True:
        title = await _evaluate(page, "document.title") or ""
        if not any(marker in title for marker in MARKERS):
            return
        left = deadline - time.monotonic()
        if left <= 0:
            raise FetchError("the Cloudflare challenge did not finish in time", fetch.CHALLENGE)
        await page.wait_for_timeout(min(left, 1) * 1000)


async def _evaluate(page, expression: str):
    # A challenge reloads the page. An evaluate call during that reload fails,
    # so wait for the new page and try again.
    for _ in range(10):
        try:
            return await page.evaluate(expression)
        except Exception:
            await page.wait_for_timeout(500)
    return await page.evaluate(expression)


async def _content(page) -> str:
    for _ in range(10):
        try:
            return await page.content()
        except Exception:
            await page.wait_for_timeout(500)
    return await page.content()


def _looks_like_challenge(html: str) -> bool:
    return any(marker in html[:50000] for marker in MARKERS)


async def _keep_cookies(context, url: str, user_agent: str) -> None:
    cookies = await context.cookies(url)
    clearance = next((c for c in cookies if c["name"] == "cf_clearance"), None)
    if clearance is None:
        return
    expires = clearance.get("expires", -1)
    if not expires or expires < 0:
        expires = time.time() + DEFAULT_COOKIE_LIFE
    _clearances[:] = [c for c in _clearances if c.domain != clearance["domain"]]
    _clearances.append(
        Clearance(
            domain=clearance["domain"],
            cookies={c["name"]: c["value"] for c in cookies},
            user_agent=user_agent,
            expires=expires - 60,
        )
    )
    log.info("kept cf_clearance domain=%s", clearance["domain"])


# --- Entry points for the API --------------------------------------------------------


async def fetch_plain(url: str, host: str, headers: dict[str, str], timeout: float) -> Result:
    """Plain HTTP, with the kept cookie when there is one. Solve a challenge one time."""
    result = await _http_with_clearance(url, host, headers, timeout)
    if not is_challenge(result):
        return result

    mark_stealth_host(host)
    async with _solve_locks.setdefault(host, asyncio.Lock()):
        # Another request can have solved the challenge while this one waited.
        if clearance_for(host) is None:
            log.info("challenge host=%s, opening Camoufox", host)
            page = await browse(url, headers, time.monotonic() + timeout)
            if clearance_for(host) is None:
                # Some targets set no cookie, but the browser can show the page.
                return page
    return await _http_with_clearance(url, host, headers, timeout)


async def _http_with_clearance(
    url: str, host: str, headers: dict[str, str], timeout: float
) -> Result:
    clearance = clearance_for(host)
    if clearance is None:
        return await fetch_http(url, headers, timeout)
    merged = {**headers, "User-Agent": clearance.user_agent}
    return await fetch_http(url, merged, timeout, cookies=clearance.cookies, impersonate="firefox")


def reset_state() -> None:
    """Forget the clearances, the stealth hosts, the locks, and the slots. Tests call it."""
    global _slots, _browser_lock
    _clearances.clear()
    _stealth_until.clear()
    _solve_locks.clear()
    _slots = None
    _browser_lock = asyncio.Lock()
