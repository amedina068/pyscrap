"""The target guard. These tests run with allow_private=False and answer DNS with a fake resolver."""

import asyncio
import socket
from urllib.parse import quote

import pytest
from conftest import TEST_KEY
from curl_cffi import CurlOpt
from fastapi.testclient import TestClient
from fixtures.ws_sw.server import LISTENER_HOST, PAGE_HOST, PageServer

from pyscrap import cloudflare, egress, fetch, guard
from pyscrap.app import create_app
from pyscrap.config import settings

PUBLIC_IP = "93.184.216.34"


@pytest.fixture
def dns(monkeypatch) -> dict[str, list[str]]:
    """Turn the guard on and answer DNS from a dict. A test changes the dict to rebind a host."""
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()
    answers: dict[str, list[str]] = {}

    async def resolve(host: str) -> list[str]:
        if host not in answers:
            raise socket.gaierror(f"unknown host {host}")
        return answers[host]

    monkeypatch.setattr(guard, "resolve", resolve)
    return answers


async def test_a_rebound_host_is_forbidden_after_the_ttl(dns, frozen_clock):
    dns["rebind.example.com"] = [PUBLIC_IP]
    await fetch.assert_public("http://rebind.example.com/")

    dns["rebind.example.com"] = ["10.0.0.1"]
    frozen_clock.advance(seconds=59)
    await fetch.assert_public("http://rebind.example.com/")
    frozen_clock.advance(seconds=2)
    with pytest.raises(fetch.ForbiddenTarget):
        await fetch.assert_public("http://rebind.example.com/")


@pytest.mark.parametrize(
    ("address", "public"),
    [(PUBLIC_IP, True), ("64:ff9b::5db8:d822", True), ("2002:5db8:d822::", True)]
    + [(a, False) for a in ("::127.0.0.1", "64:ff9b::a00:1", "2002:a00:1::", "::ffff:10.0.0.1")]
    + [(a, False) for a in ("::ffff:0:a00:1", "fec0::1", "ff0e::1", "239.1.2.3")],
)
async def test_resolve_public_checks_the_ipv4_inside_ipv6(dns, address, public):
    dns["host.example.com"] = [address]
    if public:
        assert await guard.resolve_public("host.example.com") == address
    else:
        with pytest.raises(fetch.ForbiddenTarget):
            await guard.resolve_public("host.example.com")


async def test_resolve_public_shares_the_host_cache(dns, frozen_clock, monkeypatch):
    lookups, lookup = [], guard.resolve

    async def counted(host: str) -> list[str]:
        lookups.append(host)
        return await lookup(host)

    monkeypatch.setattr(guard, "resolve", counted)
    dns["cached.example.com"] = [PUBLIC_IP]
    await fetch.assert_public("http://cached.example.com/")
    assert await guard.resolve_public("cached.example.com") == PUBLIC_IP
    assert len(lookups) == 1
    frozen_clock.advance(seconds=61)
    await guard.resolve_public("cached.example.com")
    assert len(lookups) == 2


async def test_curl_connects_to_the_address_that_the_guard_checked(dns, target, monkeypatch):
    # curl resolves *.localhost to 127.0.0.1 by itself, like a second DNS answer that rebinds.
    # The guard takes 127.0.0.2 as public. Nothing listens there.
    monkeypatch.setattr(guard, "is_global", lambda addresses: addresses == ["127.0.0.2"])
    dns["rebind.localhost"] = ["127.0.0.2"]
    port = target.url.rsplit(":", 1)[1]
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_http(f"http://rebind.localhost:{port}/html", {}, 5)
    assert target.requests == []


def test_curl_gets_every_checked_address():
    pin = fetch._pin("http://h.example.com:8080/", [PUBLIC_IP, "2001:4860::8888"])
    assert pin == {CurlOpt.RESOLVE: [f"h.example.com:8080:{PUBLIC_IP},[2001:4860::8888]"]}


async def test_the_guard_cache_holds_at_most_the_cap(dns, frozen_clock):
    hosts = [f"h{i}.example.com" for i in range(fetch.HOST_CACHE_MAX + 5)]
    for host in hosts:
        dns[host] = [PUBLIC_IP]
        await fetch.assert_public(f"http://{host}/")
    assert len(fetch._host_ok) == fetch.HOST_CACHE_MAX
    assert hosts[0] not in fetch._host_ok


def test_a_public_name_on_a_private_address_is_refused(dns, target):
    dns["files.example.com"] = ["127.0.0.1"]
    port = target.url.rsplit(":", 1)[1]
    params = {"api_key": TEST_KEY, "url": f"http://files.example.com:{port}/html"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params={**params, "render_js": "false"})
    assert response.status_code == 400
    assert response.json() == {"message": "the host files.example.com is not a public address"}
    assert target.requests == []


@pytest.fixture
def pages():
    server = PageServer()
    yield server
    server.stop()


def pin(monkeypatch, hosts: set[str]) -> None:
    """Make the egress proxy connect these hosts to 127.0.0.1 with no check."""
    check = guard.resolve_public

    async def resolve_public(host: str) -> str:
        return "127.0.0.1" if host in hosts else await check(host)

    monkeypatch.setattr(guard, "resolve_public", resolve_public)


@pytest.mark.parametrize(
    ("line", "answer"),
    [
        ("GET http://site.example.com:PORT/html", b"HTTP/1.0 200"),
        ("GET http://lan.example.com:PORT/html", b"HTTP/1.1 403"),
        ("GET http://missing.example.com:PORT/html", b"HTTP/1.1 403"),
        ("CONNECT 127.0.0.1:PORT", b"HTTP/1.1 403"),
    ],
)
async def test_the_egress_proxy_connects_only_to_public_hosts(
    dns, target, monkeypatch, line, answer
):
    dns["lan.example.com"] = ["10.0.0.1"]
    pin(monkeypatch, {"site.example.com"})
    proxy = await egress.EgressProxy.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
        port = target.url.rsplit(":", 1)[1]
        writer.write(f"{line.replace('PORT', port)} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        assert (await reader.read()).startswith(answer)
        writer.close()
    finally:
        await proxy.close()


WORKER_HOSTS = ["", "?h=localhost", "?h=127.0.0.1", "?h=%5B::1%5D"]


@pytest.mark.browser
@pytest.mark.parametrize(
    ("browser", "path", "listener_ip", "reached"),
    [
        ("chromium", "/ws", "127.0.0.1", False),
        ("chromium", "/sw", "127.0.0.1", False),
        ("chromium", "/rtc?h=127.0.0.1", "127.0.0.1", False),
        ("camoufox", "/rtc?h=127.0.0.1", "127.0.0.1", False),
        ("chromium", "/ws", PUBLIC_IP, True),
        ("camoufox", "/sw", "127.0.0.1", False),
        ("camoufox", "/ws", PUBLIC_IP, True),
        *[("chromium", "/worker" + h, "127.0.0.1", False) for h in WORKER_HOSTS],
        ("chromium", "/swproto", "127.0.0.1", False),
        ("camoufox", "/ws", "127.0.0.1", False),
        ("camoufox", "/worker", "127.0.0.1", False),
    ],
)
def test_a_page_cannot_reach_a_private_listener(
    dns, pages, monkeypatch, browser, path, listener_ip, reached
):
    dns[PAGE_HOST] = [PUBLIC_IP]
    dns[LISTENER_HOST] = [listener_ip]
    pin(monkeypatch, {PAGE_HOST, LISTENER_HOST} if reached else {PAGE_HOST})
    if browser == "camoufox":
        cloudflare.mark_stealth_host(PAGE_HOST)
    params = {"api_key": TEST_KEY, "url": pages.url + path, "wait": "1500"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 200
    assert (pages.hits > 0) is reached
    # The lifespan closed the browsers and their egress proxies.
    assert fetch._egress is None
    assert cloudflare._egress is None


@pytest.mark.browser
@pytest.mark.parametrize("browser", ["chromium", "camoufox"])
def test_a_host_that_the_proxy_refuses_is_a_fetch_error(dns, browser):
    if browser == "camoufox":
        cloudflare.mark_stealth_host("missing.example.com")
    with TestClient(create_app()) as client:
        response = client.get(
            "/api/v1/", params={"api_key": TEST_KEY, "url": "http://missing.example.com/"}
        )
    assert response.status_code == 500
    assert response.json()["message"].startswith("The target could not be read")


@pytest.mark.parametrize("allow_private", ["true", "false"])
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:1\\@example.com/",
        "http://example.com/a b",
        "http://[zz]/",
        "http://127.0.0.1.:1/",
    ],
)
async def test_the_guard_refuses_a_url_that_parsers_read_differently(
    monkeypatch, allow_private, url
):
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", allow_private)
    settings.cache_clear()
    with pytest.raises(fetch.ForbiddenTarget):
        await guard.assert_public(url)


def test_a_redirect_to_a_backslash_url_is_refused(target):
    port = target.url.rsplit(":", 1)[1]
    to = f"http://127.0.0.1:{port}\\@example.invalid/html"
    url = f"{target.url}/redirect?to={quote(to, safe='')}"
    params = {"api_key": TEST_KEY, "url": url, "render_js": "false"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 400
    assert response.json()["message"].startswith("The URL has a backslash")
    assert [r["path"] for r in target.requests] == ["/redirect"]


async def test_an_ip_host_with_a_trailing_dot_is_refused(target):
    # getaddrinfo cannot resolve "127.0.0.1.", but curl and Chromium connect to 127.0.0.1.
    port = target.url.rsplit(":", 1)[1]
    with pytest.raises(fetch.ForbiddenTarget):
        await fetch.check_target(f"http://127.0.0.1.:{port}/html")
    assert target.requests == []
