import json
import time
from urllib.parse import quote

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
from playwright.async_api import Error as PlaywrightError

from pyscrap import fetch, static_files
from pyscrap.app import create_app
from pyscrap.config import Settings
from pyscrap.params import parse_scrape_params
from pyscrap.scrape import run_scrape


async def test_run_scrape_reads_the_target(target):
    params = parse_scrape_params({"url": f"{target.url}/html", "render_js": "false"})
    response = (await run_scrape(params, {"X-Test": "one"}, "env:1", database=None)).response
    assert response.status_code == 200
    assert b"<h1>Hello fixture</h1>" in response.body
    assert target.requests[-1]["headers"]["X-Test"] == "one"


def test_create_app_uses_its_settings_and_hides_the_docs(monkeypatch, tmp_path):
    # With a web build, the app fallback answers /docs with index.html.
    monkeypatch.setattr(static_files, "STATIC_DIR", tmp_path / "missing")
    with TestClient(create_app(Settings(api_keys=["k"], _env_file=None))) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404
        response = client.get("/api/v1/", params={"api_key": "k"})
    assert response.json() == {"message": "The url parameter is required"}


def test_bearer_key_passes_and_the_api_key_param_wins():
    bearer = {"Authorization": "Bearer k"}
    with TestClient(create_app(Settings(api_keys=["k"], _env_file=None))) as client:
        response = client.get("/api/v1/", headers=bearer)
        assert response.json() == {"message": "The url parameter is required"}
        assert client.get("/api/v1/", params={"api_key": "x"}, headers=bearer).status_code == 401


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"url": "{t}/html"}, 200),
        ({"url": "{t}/html", "extract_rules": '{"t": "h1"}'}, 200),
        ({"url": "{t}/html", "screenshot": "true"}, 400),
        ({"url": "{t}/html", "api_key": "wrong"}, 401),
        ({"url": "http://127.0.0.1:1/"}, 500),
    ],
)
def test_every_response_has_the_sandbox_headers(target, params, status):
    params = {"api_key": "k", "render_js": "false"} | params
    params["url"] = params["url"].replace("{t}", target.url)
    with TestClient(create_app(Settings(api_keys=["k"], _env_file=None))) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == status
    assert response.headers["content-security-policy"] == "sandbox"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_non_ascii_url_gives_an_ascii_resolved_url(target):
    params = {"api_key": TEST_KEY, "url": f"{target.url}/wiki/日本?q=a%20b", "render_js": "false"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 404  # The fixture has no /wiki page.
    resolved = f"{target.url}/wiki/%E6%97%A5%E6%9C%AC?q=a%20b"
    assert response.headers["Spb-resolved-url"] == resolved


BROWSER = pytest.mark.browser
MODES = [("false", False), pytest.param("true", False, marks=BROWSER)]
MODES += [pytest.param("true", True, marks=BROWSER)]  # curl sends the target requests.


@pytest.mark.parametrize(("render_js", "forward"), MODES)
def test_a_redirect_gives_the_first_status_and_one_resolved_url_form(target, render_js, forward):
    hop = quote("/redirect?to=" + quote(target.url, safe=""), safe="")
    params = {"api_key": TEST_KEY, "url": f"{target.url}/redirect?to={hop}", "render_js": render_js}
    params |= {"forward_headers": "true"} if forward else {}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params=params, headers={"Spb-X-Trace": "t1"})
    assert response.status_code == 404  # The fixture has no / page.
    assert response.headers["Spb-initial-status-code"] == "302"
    assert response.headers["Spb-resolved-url"] == f"{target.url}/"
    # With forward_headers, curl sends the first hop, and only that hop gets the header.
    hops = [{k.lower() for k in r["headers"]} for r in target.requests if r["path"] == "/redirect"]
    assert [("x-trace" in names) for names in hops] == [forward, False]


async def scrape_error(url: str, render_js: str = "false") -> tuple[str, str]:
    params = parse_scrape_params({"url": url, "render_js": render_js})
    outcome = await run_scrape(params, {}, "env:1", database=None)
    return json.loads(outcome.response.body)["message"], outcome.error


async def test_a_curl_error_is_one_short_line_in_the_body_and_the_log():
    body, logged = await scrape_error("http://127.0.0.1:1/")
    assert body == logged
    assert body.startswith("The target could not be read: curl: (7) Failed to connect")
    assert "\n" not in body
    assert "curl.se" not in body
    assert "Failed to perform" not in body


def test_a_playwright_error_keeps_only_its_first_line():
    call_log = '\nCall log:\n  - navigating to "http://example.com/", waiting until "load"\n'
    error = fetch.wrap_error(
        PlaywrightError("Page.goto: net::ERR_FAILED at http://example.com/" + call_log)
    )
    assert str(error) == "net::ERR_FAILED at http://example.com/"


class BadSelectorPage:
    def set_default_timeout(self, ms: float) -> None:
        pass

    async def wait_for_selector(self, *args, **kwargs) -> None:
        raise PlaywrightError(
            'Page.wait_for_selector: Unexpected token ":" while parsing css selector "p:::bad".\nCall log:'
        )


async def test_a_selector_that_playwright_cannot_parse_is_a_bad_selector():
    with pytest.raises(fetch.BadSelector) as error:
        await fetch.page_steps(BadSelectorPage(), time.monotonic() + 5, "p:::bad", 0)
    assert str(error.value) == "wait_for 'p:::bad' is not a valid selector"


@pytest.mark.browser
async def test_a_browser_error_is_one_line_with_no_call_log():
    try:  # The shared browser belongs to the loop of this test.
        body, logged = await scrape_error("http://127.0.0.1:1/", "true")
    finally:
        await fetch.close_browser()
    assert (
        body
        == logged
        == "The target could not be read: net::ERR_UNSAFE_PORT at http://127.0.0.1:1/"
    )


@pytest.mark.browser
def test_a_bad_wait_for_selector_gives_400_and_costs_nothing(target):
    params = {"api_key": TEST_KEY, "url": f"{target.url}/html", "wait_for": "p:::bad"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 400
    assert response.headers["Spb-cost"] == "0"
    assert response.json() == {"message": "wait_for 'p:::bad' is not a valid selector"}
