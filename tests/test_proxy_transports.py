"""The transports send a request through a user proxy (PLAN 4.6)."""

import pytest
from curl_cffi.requests import AsyncSession
from fixtures.forward_proxy import ForwardProxy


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
