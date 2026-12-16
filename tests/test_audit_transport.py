"""Transport limits and deadlines: the body caps, the proxy name in errors, and the waits."""

import asyncio
import contextlib
import time
from types import SimpleNamespace

import pytest
from curl_cffi import CurlError
from playwright.async_api import Error as PlaywrightError

from pyscrap import egress, fetch, guard
from pyscrap.config import settings


class EndlessServer:
    """An upstream server that sends an HTTP answer with an endless body."""

    async def start(self) -> "EndlessServer":
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def _handle(self, reader, writer) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n")
        with contextlib.suppress(Exception):
            while True:
                writer.write(b"a" * 65536)
                await writer.drain()

    async def close(self) -> None:
        self.server.close()
        self.server.close_clients()
        await self.server.wait_closed()


async def test_the_egress_proxy_closes_an_answer_larger_than_the_cap(monkeypatch):
    async def resolve_public(host: str) -> str:
        return "127.0.0.1"

    monkeypatch.setattr(guard, "resolve_public", resolve_public)
    monkeypatch.setattr(egress, "MAX_BODY_BYTES", 256 * 1024)
    upstream = await EndlessServer().start()
    proxy = await egress.EgressProxy.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
        line = f"GET http://big.example.com:{upstream.port}/ HTTP/1.1\r\nHost: x\r\n\r\n"
        writer.write(line.encode())
        received = await asyncio.wait_for(reader.read(-1), 5)
        writer.close()
    finally:
        await proxy.close()
        await upstream.close()
    assert received.startswith(b"HTTP/1.1 200")
    assert len(received) <= egress.MAX_BODY_BYTES


@pytest.mark.parametrize("html", ["a" * 11, "é" * 6])
def test_a_page_larger_than_the_cap_is_a_fetch_error(monkeypatch, html):
    monkeypatch.setattr(fetch, "MAX_BODY_BYTES", 10)
    with pytest.raises(fetch.FetchError) as error:
        fetch.encode_page(html)
    assert str(error.value) == "the target sent more than 0 MB"


def test_a_page_at_the_cap_is_kept(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BODY_BYTES", 10)
    assert fetch.encode_page("é" * 5) == ("é" * 5).encode()


@pytest.mark.parametrize(
    "text",
    [
        "Failed to perform, curl: (5) Could not resolve proxy: Proxy.Example.com.",
        "Failed to perform, curl: (7) Failed to connect to proxy.example.com port 3128 after 1 ms",
        "net::ERR_PROXY_CONNECTION_FAILED at proxy.example.com:3128",
    ],
)
def test_an_error_names_the_proxy_by_its_label(text):
    proxy = fetch.Proxy(1, "http://user:pw@proxy.example.com:3128", "pool-a")
    error = fetch.wrap_error(CurlError(text), proxy=proxy)
    assert "proxy.example.com" not in str(error).lower()
    assert "pool-a" in str(error)


def test_a_short_proxy_host_does_not_change_other_words():
    proxy = fetch.Proxy(1, "http://p:3128", "pool-a")
    error = fetch.wrap_error(CurlError("curl: (7) Failed to connect to p port 3128"), proxy=proxy)
    assert str(error) == "curl: (7) Failed to connect to pool-a port 3128"


async def ends_at_the_deadline(waiter, limit: float = 1.0) -> None:
    """Run `waiter`, which must give a timeout FetchError before `limit` seconds."""
    started = time.monotonic()
    with pytest.raises(fetch.FetchError) as error:
        await asyncio.wait_for(waiter, 3)
    assert error.value.kind == fetch.TIMEOUT
    assert time.monotonic() - started < limit


async def test_a_wait_for_the_host_turn_ends_at_the_deadline(monkeypatch):
    monkeypatch.setenv("PYSCRAP_PER_HOST_INTERVAL", "5")
    settings.cache_clear()
    await fetch.wait_turn("example.com")  # The old call form still works.
    await ends_at_the_deadline(fetch.wait_turn("example.com", time.monotonic() + 0.2))
    lock = fetch._host_locks["example.com"]
    async with lock:  # Another request holds the turn.
        await ends_at_the_deadline(fetch.wait_turn("example.com", time.monotonic() + 0.2))
    assert not lock.locked()


async def test_a_wait_for_an_http_slot_ends_at_the_deadline():
    fetch._http_slots = asyncio.Semaphore(1)
    await fetch._http_slots.acquire()
    await ends_at_the_deadline(fetch.fetch_http("http://example.com/", {}, 0.2))


async def test_a_wait_for_a_browser_slot_ends_at_the_deadline():
    fetch._browser_slots = asyncio.Semaphore(1)
    await fetch._browser_slots.acquire()
    deadline = time.monotonic() + 0.2
    await ends_at_the_deadline(
        fetch.fetch_browser("http://example.com/", {}, deadline, None, 0, block_resources=False)
    )


@pytest.mark.parametrize("transport", ["http", "chromium"])
async def test_a_slow_dns_answer_ends_at_the_deadline(monkeypatch, transport):
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()

    async def resolve(host: str) -> list[str]:
        await asyncio.sleep(10)
        return ["93.184.216.34"]

    monkeypatch.setattr(guard, "resolve", resolve)
    url, deadline = "http://slow-dns.example.com/", time.monotonic() + 0.2
    if transport == "http":
        await ends_at_the_deadline(fetch.fetch_http(url, {}, 0.2))
    else:
        await ends_at_the_deadline(
            fetch.fetch_browser(url, {}, deadline, None, 0, block_resources=False)
        )


async def test_the_host_turns_forget_the_hosts_whose_turn_is_over(monkeypatch):
    monkeypatch.setenv("PYSCRAP_PER_HOST_INTERVAL", "0.05")
    settings.cache_clear()
    for host in ("a.example.com", "b.example.com"):
        await fetch.wait_turn(host)
    await asyncio.sleep(0.1)
    await fetch.wait_turn("c.example.com")
    assert list(fetch._host_last) == list(fetch._host_locks) == ["c.example.com"]


async def test_the_host_turns_keep_at_most_the_cap(monkeypatch):
    monkeypatch.setattr(fetch, "HOST_CACHE_MAX", 2)
    hosts = [f"{n}.example.com" for n in range(4)]
    for host in hosts:
        await fetch.wait_turn(host)
    assert list(fetch._host_last) == list(fetch._host_locks) == hosts[-2:]


async def test_a_turn_that_did_not_start_keeps_no_lock():
    await ends_at_the_deadline(fetch.wait_turn("late.example.com", time.monotonic() - 1))
    assert "late.example.com" not in fetch._host_locks


async def test_a_host_with_a_held_turn_is_kept(monkeypatch):
    monkeypatch.setattr(fetch, "HOST_CACHE_MAX", 1)
    await fetch.wait_turn("a.example.com")
    async with fetch._host_locks["a.example.com"]:
        await fetch.wait_turn("b.example.com")
        assert "a.example.com" in fetch._host_locks


class FailingClose:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    async def close(self) -> None:
        self.calls.append("browser")
        raise RuntimeError("the handler is closed")

    async def stop(self) -> None:
        self.calls.append("playwright")


async def test_a_failed_browser_close_still_stops_playwright(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(fetch, "_browser", FailingClose(calls))
    monkeypatch.setattr(fetch, "_playwright", FailingClose(calls))
    with pytest.raises(RuntimeError):
        await fetch.close_browser()
    assert calls == ["browser", "playwright"]
    assert fetch._browser is None
    assert fetch._playwright is None


class NavigatingPage:
    def __init__(self, error: Exception) -> None:
        self.error, self.waits = error, []

    async def content(self) -> str:
        raise self.error

    async def wait_for_load_state(self, state: str, timeout: float) -> None:
        self.waits.append(timeout)


async def test_a_page_that_keeps_navigating_waits_only_until_the_deadline():
    page = NavigatingPage(PlaywrightError("navigating"))
    with pytest.raises(PlaywrightError):
        await fetch._settled_content(page, time.monotonic() + 5)
    assert len(page.waits) == 5
    assert all(0 < ms <= 5000 for ms in page.waits)
    with pytest.raises(fetch.FetchError):
        await fetch._settled_content(page, time.monotonic() - 1)


async def test_only_a_playwright_error_reads_the_page_again():
    page = NavigatingPage(RuntimeError("a bug"))
    with pytest.raises(RuntimeError):
        await fetch._settled_content(page, time.monotonic() + 5)
    assert page.waits == []


async def test_a_route_stops_on_a_cancel_only_after_its_page_closed(monkeypatch):
    async def cancelled(*args) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(fetch, "_curl_route", cancelled)
    request = SimpleNamespace(resource_type="document", url="http://example.com/")
    curl = fetch.PageCurl(time.monotonic() + 5, None)
    route = SimpleNamespace(request=request)
    args = {"block_resources": False, "headers": {"x-a": "1"}, "target": request.url, "curl": curl}
    with pytest.raises(asyncio.CancelledError):
        await fetch._guard_route(route, **args)
    await curl.close()
    await fetch._guard_route(route, **args)
