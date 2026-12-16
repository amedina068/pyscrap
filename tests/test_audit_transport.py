"""Transport limits and deadlines: the body caps, the proxy name in errors, and the waits."""

import asyncio
import contextlib

import pytest
from curl_cffi import CurlError

from pyscrap import egress, fetch, guard


class EndlessServer:
    """An upstream server that sends an HTTP answer with an endless body."""

    async def start(self) -> "EndlessServer":
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def _handle(self, reader, writer) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n")
        with contextlib.suppress(Exception):
            while True:
                writer.write(b"a" * 65536)
                await writer.drain()

    async def close(self) -> None:
        self.server.close()
        self.server.close_clients()
        await self.server.wait_closed()


async def test_the_egress_proxy_closes_an_answer_larger_than_the_cap(monkeypatch):
    async def resolve_public(host: str) -> str:
        return "127.0.0.1"

    monkeypatch.setattr(guard, "resolve_public", resolve_public)
    monkeypatch.setattr(egress, "MAX_BODY_BYTES", 256 * 1024)
    upstream = await EndlessServer().start()
    proxy = await egress.EgressProxy.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
        line = f"GET http://big.example.com:{upstream.port}/ HTTP/1.1\r\nHost: x\r\n\r\n"
        writer.write(line.encode())
        received = await asyncio.wait_for(reader.read(-1), 5)
        writer.close()
    finally:
        await proxy.close()
        await upstream.close()
    assert received.startswith(b"HTTP/1.1 200")
    assert len(received) <= egress.MAX_BODY_BYTES


@pytest.mark.parametrize("html", ["a" * 11, "é" * 6])
def test_a_page_larger_than_the_cap_is_a_fetch_error(monkeypatch, html):
    monkeypatch.setattr(fetch, "MAX_BODY_BYTES", 10)
    with pytest.raises(fetch.FetchError) as error:
        fetch.encode_page(html)
    assert str(error.value) == "the target sent more than 0 MB"


def test_a_page_at_the_cap_is_kept(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BODY_BYTES", 10)
    assert fetch.encode_page("é" * 5) == ("é" * 5).encode()


@pytest.mark.parametrize(
    "text",
    [
        "Failed to perform, curl: (5) Could not resolve proxy: Proxy.Example.com.",
        "Failed to perform, curl: (7) Failed to connect to proxy.example.com port 3128 after 1 ms",
        "net::ERR_PROXY_CONNECTION_FAILED at proxy.example.com:3128",
    ],
)
def test_an_error_names_the_proxy_by_its_label(text):
    proxy = fetch.Proxy(1, "http://user:pw@proxy.example.com:3128", "pool-a")
    error = fetch.wrap_error(CurlError(text), proxy=proxy)
    assert "proxy.example.com" not in str(error).lower()
    assert "pool-a" in str(error)


def test_a_short_proxy_host_does_not_change_other_words():
    proxy = fetch.Proxy(1, "http://p:3128", "pool-a")
    error = fetch.wrap_error(CurlError("curl: (7) Failed to connect to p port 3128"), proxy=proxy)
    assert str(error) == "curl: (7) Failed to connect to pool-a port 3128"
