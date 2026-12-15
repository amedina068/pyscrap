"""Forwarded headers go only to the target host."""

from urllib.parse import quote

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
from fixtures.target import TargetServer

from pyscrap import cloudflare, fetch
from pyscrap.app import create_app

FORWARDED = {"Spb-Authorization": "Bearer secret", "Spb-X-Trace": "t1"}


@pytest.fixture
def other():
    """A second target. It has another port, so it is another host."""
    server = TargetServer().start()
    yield server
    server.stop()


def scrape(url: str, render_js: str):
    params = {"api_key": TEST_KEY, "url": url, "render_js": render_js, "forward_headers": "true"}
    with TestClient(create_app()) as client:
        return client.get("/api/v1/", params=params, headers=FORWARDED)


def sent(server: TargetServer, path: str) -> list[dict[str, str]]:
    """The headers of each request for `path`. A browser can also ask for /favicon.ico."""
    hits = [r for r in server.requests if r["path"] == path]
    return [{k.lower(): v for k, v in r["headers"].items()} for r in hits]


def test_a_redirect_to_another_host_drops_the_forwarded_headers(target, other):
    back = f"{target.url}/html"
    response = scrape(f"{target.url}/redirect?to={other.url}/redirect?to={quote(back)}", "false")
    assert response.status_code == 200
    [first] = sent(target, "/redirect")
    [last] = sent(target, "/html")
    assert (first["authorization"], last["x-trace"]) == ("Bearer secret", "t1")
    [hop] = sent(other, "/redirect")
    assert "authorization" not in hop and "x-trace" not in hop


@pytest.mark.parametrize(
    "url, same",
    [
        ("https://Example.com/a", True),
        ("https://example.com:443/b", True),
        ("http://example.com:443/", False),
        ("https://example.com:8443/", False),
        ("https://other.example.com/", False),
    ],
)
def test_the_headers_stay_on_the_scheme_host_and_port_of_the_target(url, same):
    assert fetch.same_origin(url, "https://example.com/") is same


@pytest.mark.browser
@pytest.mark.parametrize("browser", ["chromium", "camoufox"])
def test_a_page_sends_the_forwarded_headers_only_to_the_target_host(target, other, browser):
    if browser == "camoufox":
        cloudflare.mark_stealth_host("127.0.0.1")
    response = scrape(f"{target.url}/embed?src={other.url}/script.js", "true")
    assert response.status_code == 200
    [script] = sent(other, "/script.js")
    assert "authorization" not in script and "x-trace" not in script
    [page] = sent(target, "/embed")
    # Camoufox runs no Playwright route while its service workers are off, so it forwards nothing.
    expected = (None, None) if browser == "camoufox" else ("Bearer secret", "t1")
    assert (page.get("authorization"), page.get("x-trace")) == expected


@pytest.mark.browser
@pytest.mark.xfail(strict=True, reason="Chromium keeps the headers of a route on a redirect")
def test_a_browser_redirect_to_another_host_drops_the_forwarded_headers(target, other):
    assert scrape(f"{target.url}/redirect?to={other.url}/html", "true").status_code == 200
    [hop] = sent(other, "/html")
    assert "authorization" not in hop


async def test_a_clearance_keeps_only_the_cloudflare_cookies():
    names = ["cf_clearance", "__cf_bm", "cf_chl_rc_m", "session", "cf_session"]
    cookies = [{"name": n, "value": "v", "domain": ".example.com", "expires": -1} for n in names]

    class Context:
        async def cookies(self, url):
            return cookies

    await cloudflare._keep_cookies(Context(), "https://example.com/", "UA", cloudflare.DIRECT)
    kept = cloudflare.clearance_for("example.com")
    assert sorted(kept.cookies) == ["__cf_bm", "cf_chl_rc_m", "cf_clearance"]
