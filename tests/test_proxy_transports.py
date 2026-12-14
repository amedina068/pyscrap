"""The transports send a request through a user proxy (PLAN 4.6)."""

import socket
import time

import pytest
from curl_cffi.requests import AsyncSession
from fixtures.forward_proxy import ForwardProxy

from pyscrap import cloudflare, fetch, guard
from pyscrap.config import settings


@pytest.fixture
def proxy():
    server = ForwardProxy()
    yield server
    server.stop()


def via(target, path: str = "/html") -> str:
    """A target URL with a host name that only the fixture proxy can reach."""
    return target.url.replace("127.0.0.1", "site.example.com") + path


@pytest.mark.parametrize("wrong_password, status, hits", [(False, 200, 1), (True, 407, 0)])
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
    """Turn the guard on. Only site.example.com resolves, to a public address."""
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()

    async def resolve(host: str) -> list[str]:
        if host != "site.example.com":
            raise socket.gaierror(f"unknown host {host}")
        return ["93.184.216.34"]

    monkeypatch.setattr(guard, "resolve", resolve)


async def test_curl_sends_the_request_through_the_proxy(proxy, target, guarded):
    result = await fetch.fetch_http(via(target), {}, 5, proxy=fetch.Proxy(1, proxy.url))
    assert (result.status, proxy.hits) == (200, 1)


async def test_an_unknown_host_is_forbidden_with_a_proxy(proxy, guarded):
    # B-002: the proxy resolves the name, maybe to an address in its own network.
    with pytest.raises(fetch.ForbiddenTarget):
        await fetch.fetch_http("http://lan.example.com/", {}, 5, proxy=fetch.Proxy(1, proxy.url))
    assert proxy.hits == 0


@pytest.mark.parametrize("password, plain", [("pw-S3CRET", "pw-S3CRET"), ("p%40ss", "p@ss")])
async def test_the_proxy_password_is_not_in_the_error(password, plain):
    # B-003: curl puts a URL with an unknown scheme in its error text.
    bad = fetch.Proxy(1, f"socks9://user:{password}@127.0.0.1:1")
    with pytest.raises(fetch.FetchError) as error:
        await fetch.fetch_http("http://site.example.com/", {}, 5, proxy=bad)
    for text in (str(error.value), repr(bad)):
        assert password not in text and plain not in text
    assert "socks9://user:***@127.0.0.1:1" in str(error.value)


@pytest.mark.browser
@pytest.mark.parametrize("name", ["chromium", "camoufox"])
async def test_a_browser_sends_the_request_through_the_proxy(proxy, target, guarded, name):
    try:
        # Launch first, so a cold launch under load does not use the deadline (T-083).
        await (fetch if name == "chromium" else cloudflare)._get_browser()
        deadline = time.monotonic() + 20
        if name == "chromium":
            args = (deadline, None, 0, False)
            result = await fetch.fetch_browser(
                via(target), {}, *args, proxy=fetch.Proxy(1, proxy.url)
            )
        else:
            result = await cloudflare.browse(
                via(target), {}, deadline, proxy=fetch.Proxy(1, proxy.url)
            )
        assert result.status == 200 and "Hello fixture" in result.text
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
    assert solved == [two] and "Cookie" not in target.requests[0]["headers"]
    assert cloudflare.is_stealth_host(host, two) and not cloudflare.is_stealth_host(host)
    cloudflare.drop_proxy(1)
    cloudflare.drop_proxy(2)
    assert cloudflare.clearance_for(host, one) is None and not cloudflare.is_stealth_host(host, two)
    assert (host, "2") not in cloudflare._solve_locks
