"""The target guard. These tests run with allow_private=False and answer DNS with a fake resolver."""

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
from fixtures.ws_sw.server import LISTENER_HOST, PAGE_HOST, PageServer

from pyscrap import cloudflare, fetch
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
        return answers[host]

    monkeypatch.setattr(fetch, "resolve", resolve)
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


async def test_the_guard_cache_holds_at_most_the_cap(dns, frozen_clock):
    hosts = [f"h{i}.example.com" for i in range(fetch.HOST_CACHE_MAX + 5)]
    for host in hosts:
        dns[host] = [PUBLIC_IP]
        await fetch.assert_public(f"http://{host}/")
    assert len(fetch._host_ok) == fetch.HOST_CACHE_MAX
    assert hosts[-1] in fetch._host_ok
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


# Known bypasses of the browser guards. The egress proxy of T-078 closes them.
BYPASS = pytest.mark.xfail(strict=True, reason="known bypass, closed by T-078")
WORKER_HOSTS = ["", "?h=localhost", "?h=127.0.0.1", "?h=%5B::1%5D"]


@pytest.mark.browser
@pytest.mark.parametrize(
    "browser, path, listener_ip, reached",
    [
        ("chromium", "/ws", "127.0.0.1", False),
        ("chromium", "/sw", "127.0.0.1", False),
        ("chromium", "/ws", PUBLIC_IP, True),
        ("camoufox", "/sw", "127.0.0.1", False),
        ("camoufox", "/ws", PUBLIC_IP, True),
        *[
            pytest.param("chromium", "/worker" + h, "127.0.0.1", False, marks=BYPASS)
            for h in WORKER_HOSTS
        ],
        pytest.param("chromium", "/swproto", "127.0.0.1", False, marks=BYPASS),
        pytest.param("camoufox", "/ws", "127.0.0.1", False, marks=BYPASS),
        pytest.param("camoufox", "/worker", "127.0.0.1", False, marks=BYPASS),
    ],
)
def test_a_page_cannot_reach_a_private_listener(dns, pages, browser, path, listener_ip, reached):
    dns[PAGE_HOST] = [PUBLIC_IP]
    dns[LISTENER_HOST] = [listener_ip]
    if browser == "camoufox":
        cloudflare.mark_stealth_host(PAGE_HOST)
    params = {"api_key": TEST_KEY, "url": pages.url + path, "wait": "1500"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 200
    assert (pages.hits > 0) is reached
