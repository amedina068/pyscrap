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
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, cast

from curl_cffi.requests import Cookies
from playwright.async_api import Browser, BrowserContext, Page
from playwright.async_api import Error as PlaywrightError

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
    encode_page,
    fetch_http,
    ms_left,
    page_steps,
    slot,
    until,
    within,
    wrap_error,
)
from .guard import HOST_CACHE_MAX

if TYPE_CHECKING:
    from camoufox.async_api import AsyncCamoufox

log = logging.getLogger("pyscrap.cloudflare")

# Camoufox warns that its canvas noise looks like a privacy-hardened Firefox.
warnings.filterwarnings("ignore", message=".*Canvas and WebGL.*")

MARKERS = ("Just a moment", "cf-chl", "challenge-platform", "Attention Required! | Cloudflare")
STEALTH_HOURS = 6
DEFAULT_COOKIE_LIFE = 1800
DIRECT = "direct"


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
    proxy: str = DIRECT  # The proxy id that solved the challenge, or "direct".

    def covers(self, host: str) -> bool:
        bare = self.domain.lstrip(".")
        return host == bare or host.endswith("." + bare)


# A clearance, a stealth mark and a solve lock belong to one exit: a proxy id or DIRECT.
_clearances: list[Clearance] = []
_stealth_until: dict[tuple[str, str], float] = {}
_solve_locks: dict[tuple[str, str], asyncio.Lock] = {}


def _exit(proxy: fetch.Proxy | None) -> str:
    return str(proxy.id) if proxy else DIRECT


def clearance_for(host: str, proxy: fetch.Proxy | None = None) -> Clearance | None:
    now = time.time()
    _clearances[:] = [c for c in _clearances if c.expires > now]
    return next((c for c in _clearances if c.proxy == _exit(proxy) and c.covers(host)), None)


def is_stealth_host(host: str, proxy: fetch.Proxy | None = None) -> bool:
    return _stealth_until.get((host, _exit(proxy)), 0) > time.time()


def mark_stealth_host(host: str, proxy: fetch.Proxy | None = None) -> None:
    _forget_old_marks()
    key = (host, _exit(proxy))
    # Insert again at the end, so the oldest mark is always first.
    _stealth_until.pop(key, None)
    _stealth_until[key] = time.time() + STEALTH_HOURS * 3600


def _forget_old_marks() -> None:
    """Forget the oldest expired marks and their solve locks.

    Leave room for one more mark under HOST_CACHE_MAX. A mark with a held solve lock stays.
    """
    now = time.time()
    while _stealth_until:
        key = next(iter(_stealth_until))
        if _stealth_until[key] > now and len(_stealth_until) < HOST_CACHE_MAX:
            return
        if (lock := _solve_locks.get(key)) and lock.locked():
            return
        del _stealth_until[key]
        _solve_locks.pop(key, None)


def drop_proxy(proxy_id: int) -> None:
    """Forget the clearances, stealth marks and solve locks of a proxy that was edited, disabled or deleted."""
    _clearances[:] = [c for c in _clearances if c.proxy != str(proxy_id)]
    for keyed in (_stealth_until, _solve_locks):
        for key in [k for k in keyed if k[1] == str(proxy_id)]:
            del keyed[key]


# --- Camoufox -------------------------------------------------------------------

_camoufox: "AsyncCamoufox | None" = None
_browser: Browser | None = None
_browser_lock = asyncio.Lock()
_slots: asyncio.Semaphore | None = None
_egress: EgressProxy | None = None


async def _get_browser() -> Browser:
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
            # camoufox does not annotate the parameters of AsyncCamoufox.
            _camoufox = AsyncCamoufox(  # type: ignore[no-untyped-call]
                headless=True, humanize=True, firefox_user_prefs=prefs
            )
            # With no persistent_context option, AsyncCamoufox launches a Browser.
            _browser = cast(Browser, await _camoufox.__aenter__())
        return _browser


async def close() -> None:
    global _camoufox, _browser, _egress
    # Hold the lock for the whole close, as fetch.close_browser does.
    # Each step runs, also after a step that fails. The first error goes to the caller.
    async with _browser_lock:
        steps: list[Callable[[], Awaitable[object]]] = []
        steps += [_egress.close] if _egress else []
        steps += [partial(_camoufox.__aexit__, None, None, None)] if _camoufox else []
        _camoufox = _browser = _egress = None
        failed = None
        for step in steps:
            try:
                await step()
            except Exception as exc:  # noqa: BLE001 - the first error is raised after all the steps
                failed = failed or exc
        if failed:
            raise failed


async def browse(
    url: str,
    headers: dict[str, str],
    deadline: float,
    wait_for: str | None = None,
    wait_ms: int = 0,
    *,
    block_resources: bool = False,
    proxy: fetch.Proxy | None = None,
) -> Result:
    """Open the URL in Camoufox, pass the challenge, keep the cookie. Each step ends at `deadline`."""
    global _slots
    _slots = _slots or asyncio.Semaphore(settings().stealth_concurrency)
    await until(deadline, check_target, url)

    async with slot(_slots, deadline):
        browser = await fetch.ready(deadline, CHALLENGE, _get_browser)
        extra: dict[str, object] = (
            {"proxy": proxy.playwright(), "service_workers": "block"} if proxy else {}
        )
        try:
            page = await within(deadline, CHALLENGE, browser.new_page, **extra)
        except FetchError:
            raise
        except Exception as exc:  # A proxy error text can hold the proxy password.
            raise wrap_error(exc, CHALLENGE, proxy) from exc
        context = page.context
        try:
            # The challenge loads its own scripts and styles, so resources
            # are blocked only after the challenge is gone. While the
            # dom.serviceWorkers.enabled pref is off, Camoufox does not call
            # these routes, so it sends no forwarded header.
            await context.route(
                "**/*",
                lambda route: _guard_route(
                    route, block_resources=False, headers=headers, target=url
                ),
            )
            cleared = False
            try:
                response = await page.goto(
                    url, wait_until="domcontentloaded", timeout=ms_left(deadline, CHALLENGE)
                )
                await _wait_past_challenge(page, deadline)
                cleared = True
                if block_resources:
                    await context.unroute("**/*")
                    await context.route(
                        "**/*",
                        lambda route: _guard_route(
                            route, block_resources=True, headers=headers, target=url
                        ),
                    )
                await page_steps(page, deadline, wait_for, wait_ms)
                html = await _read(page, deadline, TIMEOUT, page.content)
                content = encode_page(html)
                user_agent = await _read(
                    page, deadline, TIMEOUT, page.evaluate, "navigator.userAgent"
                )
            except FetchError:
                raise
            except Exception as exc:
                # Until the challenge is gone, a timeout means the challenge did not finish.
                raise wrap_error(exc, TIMEOUT if cleared else CHALLENGE, proxy) from exc

            await _keep_cookies(context, url, user_agent, _exit(proxy))
            # After a challenge, `response` is the challenge page. The page
            # that the browser shows now has no status of its own, so it is 200.
            passed = not _looks_like_challenge(html)
            status = 200 if passed else (response.status if response else 403)
            return Result(
                status=status,
                url=page.url,
                content=content,
                content_type="text/html; charset=utf-8",
                text=html,
            )
        finally:
            await context.close()


async def _wait_past_challenge(page: Page, deadline: float) -> None:
    # Check the title at least one time, also when the budget is spent.
    while True:
        title = await _read(page, deadline, CHALLENGE, page.evaluate, "document.title") or ""
        if not any(marker in title for marker in MARKERS):
            return
        left = deadline - time.monotonic()
        if left <= 0:
            raise FetchError("the Cloudflare challenge did not finish in time", fetch.CHALLENGE)
        await page.wait_for_timeout(min(left, 1) * 1000)


async def _read[*Ts, T](
    page: Page, deadline: float, kind: str, step: Callable[[*Ts], Awaitable[T]], *args: *Ts
) -> T:
    """Await the page read `step(*args)`.

    A challenge reloads the page, and a read during the reload fails. Wait for the new page
    and read again, but only until `deadline`. Then raise a FetchError of `kind`.
    """
    for _ in range(10):
        try:
            return await step(*args)
        except PlaywrightError:
            await page.wait_for_timeout(min(500, ms_left(deadline, kind)))
    return await step(*args)


def _looks_like_challenge(html: str) -> bool:
    return any(marker in html[:50000] for marker in MARKERS)


def _is_cloudflare(name: str) -> bool:
    return name in ("cf_clearance", "__cf_bm") or name.startswith("cf_chl_")


async def _keep_cookies(context: BrowserContext, url: str, user_agent: str, exit_id: str) -> None:
    cookies = await context.cookies(url)
    clearance = next((c for c in cookies if c["name"] == "cf_clearance"), None)
    if clearance is None:
        return
    expires = clearance.get("expires", -1)
    if not expires or expires < 0:
        expires = time.time() + DEFAULT_COOKIE_LIFE
    domain = clearance["domain"]
    _clearances[:] = [c for c in _clearances if (c.domain, c.proxy) != (domain, exit_id)]
    _clearances.append(
        Clearance(
            domain=clearance["domain"],
            # Only the Cloudflare cookies. A target session cookie must not go to other keys.
            cookies={c["name"]: c["value"] for c in cookies if _is_cloudflare(c["name"])},
            user_agent=user_agent,
            expires=expires - 60,
            proxy=exit_id,
        )
    )
    del _clearances[:-HOST_CACHE_MAX]  # The oldest clearance goes first.
    log.info("kept cf_clearance domain=%s", clearance["domain"])


# --- Entry points for the API --------------------------------------------------------


async def fetch_plain(
    url: str,
    host: str,
    headers: dict[str, str],
    timeout: float,
    proxy: fetch.Proxy | None = None,
    *,
    deadline: float | None = None,
) -> Result:
    """Plain HTTP, with the kept cookie when there is one. Solve a challenge one time.

    One deadline covers the first HTTP request, the Camoufox solve and the second HTTP request.
    It is `deadline` (time.monotonic) when it is set, else `timeout` seconds from now.
    """
    if deadline is None:
        deadline = time.monotonic() + timeout
    result = await _http_with_clearance(url, host, headers, deadline, proxy)
    if not is_challenge(result):
        return result

    mark_stealth_host(host, proxy)
    async with slot(_solve_locks.setdefault((host, _exit(proxy)), asyncio.Lock()), deadline):
        # Another request can have solved the challenge while this one waited.
        if clearance_for(host, proxy) is None:
            log.info("challenge host=%s, opening Camoufox", host)
            page = await browse(url, headers, deadline, proxy=proxy)
            if clearance_for(host, proxy) is None:
                # Some targets set no cookie, but the browser can show the page.
                return page
    return await _http_with_clearance(url, host, headers, deadline, proxy)


async def _http_with_clearance(
    url: str, host: str, headers: dict[str, str], deadline: float, proxy: fetch.Proxy | None
) -> Result:
    timeout = ms_left(deadline) / 1000
    clearance = clearance_for(host, proxy)
    if clearance is None:
        return await fetch_http(url, headers, timeout, proxy=proxy)
    merged = {**headers, "User-Agent": clearance.user_agent}
    # With a domain, curl sends the cookies only to that domain, not to each redirect hop.
    cookies = Cookies()
    for name, value in clearance.cookies.items():
        cookies.set(name, value, domain=clearance.domain)
    return await fetch_http(
        url, merged, timeout, cookies=cookies, impersonate="firefox", proxy=proxy
    )


def reset_state() -> None:
    """Forget the clearances, the stealth hosts, the locks, and the slots. Tests call it."""
    global _slots, _browser_lock
    _clearances.clear()
    _stealth_until.clear()
    _solve_locks.clear()
    _slots = None
    _browser_lock = asyncio.Lock()
