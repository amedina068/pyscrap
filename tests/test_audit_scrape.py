"""The scrape flow: extract_rules off the event loop, and one deadline for each wait."""

import threading
import time

import httpx
import pytest
from conftest import TEST_KEY

from pyscrap import fetch, scrape
from pyscrap.config import settings
from pyscrap.params import parse_scrape_params

RULES = '{"title": "h1"}'


@pytest.fixture
def slow_extract(monkeypatch):
    """Replace extract with a stand-in for a slow XPath. It runs until the test releases it."""
    started, release = threading.Event(), threading.Event()

    def extract(text, rules, base_url):
        started.set()
        release.wait(5)
        return {"title": "late"}

    monkeypatch.setattr(scrape, "extract", extract)
    yield started, release
    release.set()


def test_health_answers_while_a_slow_extract_runs(live_server, target, slow_extract):
    started, release = slow_extract
    params = {
        "api_key": TEST_KEY,
        "url": f"{target.url}/html",
        "extract_rules": RULES,
        "render_js": "false",
    }
    answers = []
    request = threading.Thread(
        target=lambda: answers.append(
            httpx.get(f"{live_server}/api/v1/", params=params, timeout=10)
        )
    )
    request.start()
    assert started.wait(5)

    began = time.monotonic()
    health = httpx.get(f"{live_server}/health", timeout=2)
    assert health.status_code == 200
    assert time.monotonic() - began < 0.5

    release.set()
    request.join(10)
    assert answers[0].json() == {"title": "late"}


def test_a_slow_extract_gets_the_timeout_answer_at_the_deadline(app_client, target, slow_extract):
    params = {
        "api_key": TEST_KEY,
        "url": f"{target.url}/html",
        "extract_rules": RULES,
        "render_js": "false",
    }
    began = time.monotonic()
    response = app_client.get("/api/v1/", params={**params, "timeout": "1000"})
    assert time.monotonic() - began < 2
    assert response.status_code == 500
    assert response.json() == {"message": "The target did not answer in 1 s"}
    assert response.headers["Spb-cost"] == "0"


async def test_a_slow_extract_is_an_answered_timeout(target, slow_extract):
    params = parse_scrape_params(
        {
            "url": f"{target.url}/html",
            "extract_rules": RULES,
            "render_js": "false",
            "timeout": "1000",
        }
    )
    outcome = await scrape.run_scrape(params, {}, "env:1", database=None)
    # The target sent its answer, so the request counts. The log row has the timeout kind.
    assert (outcome.answered, outcome.kind) == (True, fetch.TIMEOUT)
    assert outcome.error == "The target did not answer in 1 s"


async def test_a_wait_for_the_host_turn_ends_at_the_request_deadline(monkeypatch, target):
    monkeypatch.setenv("PYSCRAP_PER_HOST_INTERVAL", "5")
    settings.cache_clear()
    params = parse_scrape_params(
        {"url": f"{target.url}/html", "render_js": "false", "timeout": "1000"}
    )
    await fetch.wait_turn("127.0.0.1")  # Another request took the turn of the host.

    began = time.monotonic()
    outcome = await scrape.run_scrape(params, {}, "env:1", database=None)
    assert time.monotonic() - began < 1.5
    assert outcome.response.status_code == 500
    assert (outcome.answered, outcome.kind) == (False, fetch.TIMEOUT)
    assert outcome.error == "The target did not answer in 1 s"


async def test_the_http_path_gets_the_request_deadline(monkeypatch, target):
    seen = {}
    real = scrape.cloudflare.fetch_plain

    async def fetch_plain(*args, **kwargs):
        seen.update(kwargs)
        return await real(*args, **kwargs)

    monkeypatch.setattr(scrape.cloudflare, "fetch_plain", fetch_plain)
    params = parse_scrape_params({"url": f"{target.url}/html", "render_js": "false"})
    began = time.monotonic()
    outcome = await scrape.run_scrape(params, {}, "env:1", database=None)
    assert outcome.response.status_code == 200
    # The fetch gets the deadline of the request. It does not start a new full timeout.
    assert began < seen["deadline"] <= time.monotonic() + settings().timeout
