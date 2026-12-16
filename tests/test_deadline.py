"""One request deadline covers the Chromium attempt and the Camoufox fallback."""

import asyncio
import time

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
from fixtures.target import CHALLENGE
from fixtures.ws_sw.server import PAGE_HOST, PageServer

from pyscrap import cloudflare, fetch
from pyscrap.app import create_app


@pytest.fixture
def slow_challenge():
    server = PageServer()
    yield server.url + "/challenge"
    server.stop()


@pytest.mark.browser
def test_a_challenge_fallback_ends_at_the_request_deadline(slow_challenge):
    params = {"api_key": TEST_KEY, "url": slow_challenge + "?s=1.5", "timeout": "3000"}
    with TestClient(create_app()) as client:
        # Launch both browsers first, so a cold launch does not count.
        client.portal.call(fetch._get_browser)
        client.portal.call(cloudflare._get_browser)
        started = time.monotonic()
        response = client.get("/api/v1/", params=params)
        took = time.monotonic() - started
    assert response.status_code == 500
    assert took <= 5, f"the request took {took:.1f} s"


@pytest.mark.browser
def test_a_slow_page_in_camoufox_is_a_challenge_that_did_not_finish(slow_challenge):
    cloudflare.mark_stealth_host(PAGE_HOST)
    params = {"api_key": TEST_KEY, "url": slow_challenge + "?s=10", "timeout": "5000"}
    with TestClient(create_app()) as client:
        client.portal.call(cloudflare._get_browser)
        response = client.get("/api/v1/", params=params)
    assert response.json() == {"message": "The Cloudflare challenge did not finish"}


async def test_within_starts_no_step_after_the_deadline():
    with pytest.raises(fetch.FetchError):
        await fetch.within(time.monotonic() - 1, fetch.TIMEOUT, pytest.fail)


@pytest.mark.parametrize("module", [fetch, cloudflare])
async def test_a_cold_browser_launch_ends_at_the_request_deadline(monkeypatch, module):
    release = asyncio.Event()

    async def cold_launch():
        await asyncio.wait_for(release.wait(), 2)

    monkeypatch.setattr(module, "_get_browser", cold_launch)
    started = time.monotonic()
    with pytest.raises(fetch.FetchError):
        if module is fetch:
            await fetch.fetch_browser(
                "http://example.com/", {}, started + 0.5, None, 0, block_resources=False
            )
        else:
            await cloudflare.browse("http://example.com/", {}, started + 0.5)
    assert time.monotonic() - started < 1.5
    release.set()  # The launch goes on for the next request.
    await asyncio.sleep(0.01)


async def test_http_then_camoufox_then_http_share_one_deadline(monkeypatch):
    challenge = fetch.Result(403, "http://example.com/", CHALLENGE, "text/html", CHALLENGE.decode())

    async def fetch_http(url, headers, timeout, **options):
        await asyncio.sleep(timeout / 2)
        return challenge

    async def browse(url, headers, deadline, proxy=None):
        await asyncio.sleep((deadline - time.monotonic()) / 2)
        cloudflare._clearances.append(
            cloudflare.Clearance("example.com", {}, "ua", time.time() + 600)
        )
        return challenge

    monkeypatch.setattr(cloudflare, "fetch_http", fetch_http)
    monkeypatch.setattr(cloudflare, "browse", browse)
    started = time.monotonic()
    await cloudflare.fetch_plain("http://example.com/", "example.com", {}, 2)
    assert time.monotonic() - started < 2


async def test_a_deadline_between_redirects_is_a_timeout(target, monkeypatch):
    check = fetch.check_target

    async def slow_check(url):
        await asyncio.sleep(0.3)
        return await check(url)

    monkeypatch.setattr(fetch, "check_target", slow_check)
    with pytest.raises(fetch.FetchError) as error:
        await fetch.fetch_http(target.url + "/redirect?to=/html", {}, 0.5)
    assert error.value.kind == fetch.TIMEOUT
