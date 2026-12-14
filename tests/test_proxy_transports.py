"""The transports send a request through a user proxy (PLAN 4.6)."""

import pytest
from curl_cffi.requests import AsyncSession
from fixtures.forward_proxy import ForwardProxy

from pyscrap import cloudflare, fetch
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
