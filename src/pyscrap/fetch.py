"""Fetch one target URL: plain HTTP with a Chrome TLS fingerprint, or a real Chromium."""

import asyncio
import ipaddress
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import Timeout as CurlTimeout
from playwright.async_api import Browser, Playwright, Route, WebSocketRoute, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeout

from . import clock, egress
from .config import settings

MAX_REDIRECTS = 10
# ScrapingBee blocks these resource types when block_resources is true (its default).
BLOCKED_TYPES = {"image", "media", "font", "stylesheet"}


# The outcome kinds (PLAN 12.3). FetchError.kind and request_log.kind use the same words.
OK, TARGET_ERROR, BLOCKED = "ok", "target_error", "blocked"
TIMEOUT, CHALLENGE = "timeout", "challenge"


class FetchError(Exception):
    """The target could not be read. The API answers 500.

    `kind` is TIMEOUT, CHALLENGE, or TARGET_ERROR. It selects the error message.
    """

    def __init__(self, message: str, kind: str = TARGET_ERROR) -> None:
        super().__init__(message)
        self.kind = kind


def wrap_error(exc: Exception, timeout_kind: str = TIMEOUT) -> FetchError:
    """Make a FetchError from a curl_cffi or Playwright error. A timeout gets `timeout_kind`."""
    kind = timeout_kind if isinstance(exc, CurlTimeout | PlaywrightTimeout) else TARGET_ERROR
    return FetchError(f"{type(exc).__name__}: {exc}", kind)


def ms_left(deadline: float, kind: str = TIMEOUT) -> float:
    """Return the ms until `deadline` (time.monotonic). Raise a FetchError of `kind` after it."""
    left = (deadline - time.monotonic()) * 1000
    if left <= 0:
        raise FetchError("the request deadline passed", kind)
    return left


async def within(deadline: float, kind: str, step):
    """Await a browser step that has no timeout. A page or context that comes too late is closed."""
    task = asyncio.ensure_future(step)
    done, _ = await asyncio.wait([task], timeout=ms_left(deadline, kind) / 1000)
    if not done:
        task.add_done_callback(
            lambda t: t.cancelled() or t.exception() or asyncio.ensure_future(t.result().close())
        )
        raise FetchError("the request deadline passed", kind)
    return task.result()


class ForbiddenTarget(Exception):
    """The target URL is not allowed. The API answers 400."""


@dataclass
class Result:
    status: int
    url: str
    content: bytes
    content_type: str
    text: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


# --- Target guard -----------------------------------------------------------

# A host answer expires, so a host that rebinds to a private address is checked again.
HOST_TTL = 60
HOST_CACHE_MAX = 10_000
# host -> (public, expiry time as a Unix timestamp)
_host_ok: dict[str, tuple[bool, float]] = {}


async def assert_public(url: str) -> None:
    """Refuse a URL that is not http(s) or that points into a private network.

    The service runs on a home machine. Without this check, a caller could use
    it to read the home LAN, the tailnet or localhost.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ForbiddenTarget(f"only http and https URLs are allowed: {url}")
    if settings().allow_private:
        return
    if not await _is_public_host(parts.hostname):
        raise ForbiddenTarget(f"the host {parts.hostname} is not a public address")


async def resolve(host: str) -> list[str]:
    """Return the addresses of a host. Tests replace this function to answer DNS."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def resolve_public(host: str) -> str:
    """Return a checked public address of the host. Refuse a private or unknown host."""
    try:
        addresses = await resolve(host)
    except OSError as exc:
        raise ForbiddenTarget(f"the host {host} has no address") from exc
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise ForbiddenTarget(f"the host {host} is not a public address")
    return addresses[0]


async def _is_public_host(host: str) -> bool:
    now = clock.now().timestamp()
    cached = _host_ok.get(host)
    if cached and cached[1] > now:
        return cached[0]
    try:
        addresses = await resolve(host)
    except socket.gaierror:
        # An unknown host fails later as a fetch error, not as a forbidden target.
        return True
    ok = all(ipaddress.ip_address(address).is_global for address in addresses)
    # Insert again at the end, then drop the oldest hosts above the cap.
    _host_ok.pop(host, None)
    _host_ok[host] = (ok, now + HOST_TTL)
    while len(_host_ok) > HOST_CACHE_MAX:
        del _host_ok[next(iter(_host_ok))]
    return ok


# --- Politeness ---------------------------------------------------------------

_host_locks: dict[str, asyncio.Lock] = {}
_host_last: dict[str, float] = {}


async def wait_turn(host: str) -> None:
    """Keep at least `per_host_interval` seconds between two starts on one host."""
    lock = _host_locks.setdefault(host, asyncio.Lock())
    async with lock:
        gap = settings().per_host_interval - (time.monotonic() - _host_last.get(host, 0.0))
        if gap > 0:
            await asyncio.sleep(gap)
        _host_last[host] = time.monotonic()


# --- Plain HTTP ---------------------------------------------------------------

_http_slots: asyncio.Semaphore | None = None


async def fetch_http(
    url: str,
    headers: dict[str, str],
    timeout: float,
    cookies: dict[str, str] | None = None,
    impersonate: str = "chrome",
) -> Result:
    global _http_slots
    _http_slots = _http_slots or asyncio.Semaphore(settings().http_concurrency)

    async with _http_slots, AsyncSession(impersonate=impersonate, cookies=cookies) as session:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            await assert_public(current)
            try:
                response = await session.get(
                    current, headers=headers, timeout=timeout, allow_redirects=False
                )
            except Exception as exc:  # curl_cffi raises one class per curl error
                raise wrap_error(exc) from exc

            location = response.headers.get("location")
            if response.status_code in (301, 302, 303, 307, 308) and location:
                current = urljoin(current, location)
                continue

            content_type = response.headers.get("content-type", "")
            return Result(
                status=response.status_code,
                url=current,
                content=response.content,
                content_type=content_type,
                text=response.text if _is_text(content_type) else None,
                headers=dict(response.headers),
            )
        raise FetchError(f"more than {MAX_REDIRECTS} redirects")


def _is_text(content_type: str) -> bool:
    ct = content_type.lower()
    return ct == "" or ct.startswith("text/") or "json" in ct or "xml" in ct or "javascript" in ct


# --- Chromium -----------------------------------------------------------------

_playwright: Playwright | None = None
_browser: Browser | None = None
_browser_lock = asyncio.Lock()
_browser_slots: asyncio.Semaphore | None = None
_egress: "egress.EgressProxy | None" = None
CONTEXT = {"locale": "en-US", "service_workers": "block"}


async def _get_browser() -> Browser:
    global _playwright, _browser, _egress
    async with _browser_lock:
        if _browser is None or not _browser.is_connected():
            args = []
            if not settings().allow_private:
                # All traffic goes through the egress proxy. <-loopback> includes loopback.
                _egress = _egress or await egress.EgressProxy.start()
                args = [
                    f"--proxy-server=127.0.0.1:{_egress.port}",
                    "--proxy-bypass-list=<-loopback>",
                ]
            _playwright = _playwright or await async_playwright().start()
            _browser = await _playwright.chromium.launch(
                executable_path=settings().chromium_path or None, args=args
            )
        return _browser


async def close_browser() -> None:
    global _playwright, _browser, _egress
    if _browser is not None:
        await _browser.close()
    if _playwright is not None:
        await _playwright.stop()
    if _egress is not None:
        await _egress.close()
    _browser = _playwright = _egress = None


async def fetch_browser(
    url: str,
    headers: dict[str, str],
    deadline: float,
    wait_for: str | None,
    wait_ms: int,
    block_resources: bool,
) -> Result:
    global _browser_slots
    _browser_slots = _browser_slots or asyncio.Semaphore(settings().browser_concurrency)
    await assert_public(url)

    async with _browser_slots:
        browser = await _get_browser()
        step = browser.new_context(**CONTEXT, extra_http_headers=headers or None)
        context = await within(deadline, TIMEOUT, step)
        try:
            await context.route("**/*", lambda route: _guard_route(route, block_resources))
            await context.route_web_socket("**/*", guard_web_socket)
            page = await within(deadline, TIMEOUT, context.new_page())
            try:
                response = await page.goto(url, wait_until="load", timeout=ms_left(deadline))
                await page_steps(page, deadline, wait_for, wait_ms)
                html = await _settled_content(page)
            except FetchError:
                raise
            except Exception as exc:
                raise wrap_error(exc) from exc

            return Result(
                status=response.status if response else 200,
                url=page.url,
                content=html.encode(),
                content_type="text/html; charset=utf-8",
                text=html,
            )
        finally:
            await context.close()


async def page_steps(page, deadline: float, wait_for: str | None, wait_ms: int) -> None:
    """Run the wait steps after the page loads. Each step ends at `deadline`."""
    page.set_default_timeout(ms_left(deadline))
    if wait_for:
        await page.wait_for_selector(wait_for, state="attached", timeout=ms_left(deadline))
    if wait_ms:
        await page.wait_for_timeout(min(wait_ms, ms_left(deadline)))


async def _guard_route(route: Route, block_resources: bool) -> None:
    request = route.request
    if block_resources and request.resource_type in BLOCKED_TYPES:
        await route.abort()
        return
    if not request.url.startswith(("http:", "https:")):
        # data: and blob: URLs never leave the browser.
        await route.continue_()
        return
    try:
        await assert_public(request.url)
    except ForbiddenTarget:
        await route.abort()
        return
    await route.continue_()


async def guard_web_socket(ws: WebSocketRoute) -> None:
    """Close a WebSocket to a private address. The HTTP route guard does not see WebSockets."""
    try:
        # ws:// becomes http://, and wss:// becomes https://.
        await assert_public("http" + ws.url.removeprefix("ws"))
    except ForbiddenTarget:
        await ws.close()
        return
    ws.connect_to_server()


async def _settled_content(page) -> str:
    # A page that redirects with JavaScript can be in the middle of a
    # navigation when the content is read. Wait for it, then try again.
    for _ in range(5):
        try:
            return await page.content()
        except Exception:
            await page.wait_for_load_state("load")
    return await page.content()


def reset_state() -> None:
    """Forget the host cache, the host turns, the slots, and the browser lock. Tests call it."""
    global _http_slots, _browser_slots, _browser_lock
    _host_ok.clear()
    _host_locks.clear()
    _host_last.clear()
    _http_slots = _browser_slots = None
    _browser_lock = asyncio.Lock()
