"""The transports send a request through a user proxy."""

import json
import socket
import time

import pytest
from curl_cffi.requests import AsyncSession
from fixtures.forward_proxy import ForwardProxy
from fixtures.ws_sw.server import LISTENER_HOST, PAGE_HOST, PageServer

from pyscrap import cloudflare, fetch, guard, proxies
from pyscrap.config import settings
from pyscrap.params import parse_scrape_params
from pyscrap.scrape import run_scrape


@pytest.fixture
def proxy():
    server = ForwardProxy()
    yield server
    server.stop()


def via(target, path: str = "/html") -> str:
    """A target URL with a host name that only the fixture proxy can reach."""
    return target.url.replace("127.0.0.1", "site.example.com") + path


@pytest.mark.parametrize(("wrong_password", "status", "hits"), [(False, 200, 1), (True, 407, 0)])
async def test_the_fixture_proxy_counts_a_curl_request(proxy, target, wrong_password, status, hits):
    proxy.wrong_password = wrong_password
    async with AsyncSession() as session:
        response = await session.get(via(target), proxy=proxy.url)
    assert (response.status_code, proxy.hits, len(target.requests)) == (status, hits, hits)


@pytest.mark.browser
@pytest.mark.parametrize("allow_private", ["true", "false"])
@pytest.mark.parametrize("name", ["chromium", "camoufox"])
async def test_spike_a_browser_context_sends_its_requests_through_the_proxy(
    proxy, target, monkeypatch, name, allow_private
):
    # With allow_private=false, the browser starts with the egress proxy. The context proxy wins.
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", allow_private)
    settings.cache_clear()
    server = {"server": f"http://127.0.0.1:{proxy.port}"}
    options = {**server, "username": proxy.username, "password": proxy.password}
    module = fetch if name == "chromium" else cloudflare
    try:
        browser = await module._get_browser()
        page = await (await browser.new_context(proxy=options)).new_page()
        response = await page.goto(via(target))
        assert response.status == 200
        assert via(target) in proxy.targets
    finally:
        await (fetch.close_browser() if name == "chromium" else cloudflare.close())


@pytest.fixture
def guarded(monkeypatch):
    """Turn the guard on. Only site.example.com and the page hosts resolve, to a public address."""
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()

    async def resolve(host: str) -> list[str]:
        if host not in ("site.example.com", PAGE_HOST, LISTENER_HOST):
            raise socket.gaierror(f"unknown host {host}")
        return ["93.184.216.34"]

    monkeypatch.setattr(guard, "resolve", resolve)


async def test_curl_sends_the_request_through_the_proxy(proxy, target, guarded):
    result = await fetch.fetch_http(via(target), {}, 5, proxy=fetch.Proxy(1, proxy.url))
    assert (result.status, proxy.hits) == (200, 1)


@pytest.mark.parametrize("with_proxy", [False, True])
async def test_an_unknown_host_is_a_fetch_error(proxy, guarded, with_proxy):
    # A 500, as in a browser. The proxy must not resolve a name that the guard did not check.
    user_proxy = fetch.Proxy(1, proxy.url) if with_proxy else None
    with pytest.raises(fetch.FetchError) as error:
        await fetch.fetch_http("http://lan.example.com/", {}, 5, proxy=user_proxy)
    assert error.value.kind == fetch.TARGET_ERROR
    assert proxy.hits == 0


@pytest.mark.parametrize(("password", "plain"), [("pw-S3CRET", "pw-S3CRET"), ("p%40ss", "p@ss")])
async def test_the_proxy_password_is_not_in_the_error(password, plain):
    # curl puts a URL with an unknown scheme in its error text.
    bad = fetch.Proxy(1, f"socks9://user:{password}@127.0.0.1:1")
    with pytest.raises(fetch.FetchError) as error:
        await fetch.fetch_http("http://site.example.com/", {}, 5, proxy=bad)
    for text in (str(error.value), repr(bad)):
        assert password not in text
        assert plain not in text
    assert "socks9://user:***@proxy" in str(error.value)  # No proxy host or port.


@pytest.mark.browser
@pytest.mark.parametrize("name", ["chromium", "camoufox"])
async def test_a_browser_sends_the_request_through_the_proxy(proxy, target, guarded, name):
    try:
        # Launch first, so a cold launch under load does not use the deadline.
        await (fetch if name == "chromium" else cloudflare)._get_browser()
        deadline = time.monotonic() + 20
        if name == "chromium":
            args = (deadline, None, 0)
            result = await fetch.fetch_browser(
                via(target), {}, *args, block_resources=False, proxy=fetch.Proxy(1, proxy.url)
            )
        else:
            result = await cloudflare.browse(
                via(target), {}, deadline, proxy=fetch.Proxy(1, proxy.url)
            )
        assert result.status == 200
        assert "Hello fixture" in result.text
        assert via(target) in proxy.targets
    finally:
        await (fetch.close_browser() if name == "chromium" else cloudflare.close())


async def test_a_clearance_belongs_to_the_proxy_that_solved_it(proxy, target, monkeypatch):
    one, two, host = (
        fetch.Proxy(1, "http://a:b@127.0.0.1:9"),
        fetch.Proxy(2, proxy.url),
        "site.example.com",
    )
    seen = cloudflare.Clearance(host, {"cf_clearance": "one"}, "ua", time.time() + 600, proxy="1")
    cloudflare._clearances.append(seen)
    solved = []

    async def browse(url, headers, deadline, proxy=None):
        solved.append(proxy)
        return "page"

    monkeypatch.setattr(cloudflare, "browse", browse)
    assert await cloudflare.fetch_plain(via(target, "/challenge"), host, {}, 5, proxy=two) == "page"
    assert solved == [two]
    assert "Cookie" not in target.requests[0]["headers"]
    assert cloudflare.is_stealth_host(host, two)
    assert not cloudflare.is_stealth_host(host)
    cloudflare.drop_proxy(1)
    cloudflare.drop_proxy(2)
    assert cloudflare.clearance_for(host, one) is None
    assert not cloudflare.is_stealth_host(host, two)
    assert (host, "2") not in cloudflare._solve_locks


LOOPBACK = [("chromium", p) for p in ("/ws", "/sw", "/worker", "/worker?h=127.0.0.1")]
LOOPBACK += [("chromium", "/worker?h=%5B::1%5D")] + [
    ("camoufox", p) for p in ("/ws", "/sw", "/worker")
]


@pytest.mark.browser
@pytest.mark.parametrize(("name", "path"), LOOPBACK)
async def test_a_proxied_page_cannot_reach_the_loopback_of_this_host(
    proxy, guarded, monkeypatch, name, path
):
    # The user proxy replaces the egress filter (no chaining). The fixture proxy refuses
    # the listener port, so a listener hit can only come from a connection that skips the proxy.
    pages = PageServer()
    port, connect = pages._listeners[0].getsockname()[1], socket.create_connection

    def create_connection(address, *args, **kwargs):
        if address[1] == port:
            raise ConnectionRefusedError("the fixture proxy refuses the listener")
        return connect(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", create_connection)
    user_proxy = fetch.Proxy(1, proxy.url)
    try:
        await (fetch if name == "chromium" else cloudflare)._get_browser()
        deadline = time.monotonic() + 20
        if name == "chromium":
            await fetch.fetch_browser(
                pages.url + path, {}, deadline, None, 1500, block_resources=False, proxy=user_proxy
            )
        else:
            await cloudflare.browse(pages.url + path, {}, deadline, wait_ms=1500, proxy=user_proxy)
        assert any(t.startswith(pages.url) for t in proxy.targets)
        assert pages.hits == 0
    finally:
        await (fetch.close_browser() if name == "chromium" else cloudflare.close())
        pages.stop()


@pytest.fixture
def silent_proxy():
    """A proxy that takes the connection and never answers."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"


@pytest.mark.parametrize(
    ("dead", "message"),
    [
        ("silent", "The target did not answer in 1 s through the proxy qa-proxy"),
        ("closed", "The target could not be read through the proxy qa-proxy: curl: (7) "),
    ],
)
async def test_a_proxy_error_names_the_proxy(silent_proxy, database, dead, message):
    url = silent_proxy if dead == "silent" else "http://127.0.0.1:1"
    await proxies.add(database, "qa-proxy", url)
    params = {"url": "http://site.example.com/", "render_js": "false", "timeout": "1000"}
    outcome = await run_scrape(parse_scrape_params(params), {}, "env:1", database=database)
    body = json.loads(outcome.response.body)["message"]
    assert outcome.response.status_code == 500
    assert body.startswith(message)
    assert outcome.error == body  # The log row stores the same text.
