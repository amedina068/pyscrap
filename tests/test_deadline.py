"""One request deadline covers the Chromium attempt and the Camoufox fallback."""

import time

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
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
