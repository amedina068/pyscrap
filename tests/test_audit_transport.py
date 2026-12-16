"""Transport limits and deadlines: the body caps, the proxy name in errors, and the waits."""

import asyncio
import contextlib

import pytest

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
