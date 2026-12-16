"""A forward proxy for all browser traffic, workers and WebSockets included.

It connects only to the public address that it checked, so DNS rebinding has no effect.
"""

import asyncio
import contextlib
from urllib.parse import urlsplit

from . import guard

# Chromium and Firefox turn this empty 403 from a proxy into a navigation error.
REFUSED = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
HOP_HEADERS = (b"connection:", b"keep-alive:", b"proxy-connection:", b"proxy-authorization:")
# A connection that sends more bytes to the browser is closed. fetch uses the same cap.
MB = 1024 * 1024
MAX_BODY_BYTES = 50 * MB


class EgressProxy:
    """A proxy on 127.0.0.1 with a random port. Call `close` when the browser closes."""

    _server: asyncio.Server
    port: int

    @classmethod
    async def start(cls) -> "EgressProxy":
        proxy = cls()
        proxy._server = await asyncio.start_server(proxy._handle, "127.0.0.1", 0)
        proxy.port = proxy._server.sockets[0].getsockname()[1]
        return proxy

    def firefox_prefs(self) -> dict[str, object]:
        """Firefox settings that send all traffic, loopback included, through the proxy."""
        return {
            "network.proxy.type": 1,
            "network.proxy.http": "127.0.0.1",
            "network.proxy.http_port": self.port,
            "network.proxy.ssl": "127.0.0.1",
            "network.proxy.ssl_port": self.port,
            "network.proxy.allow_hijacking_localhost": True,
            "network.proxy.no_proxies_on": "",
        }

    async def close(self) -> None:
        """Close the proxy. An error here must not stop the close of the browser."""
        with contextlib.suppress(Exception):
            self._server.close()
            self._server.close_clients()
            await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream: asyncio.StreamWriter | None = None
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
            request_line, _, rest = head.partition(b"\r\n")
            method, target, version = request_line.decode("latin-1").split(" ")
            parts = urlsplit("//" + target if method == "CONNECT" else target)
            if method != "CONNECT" and parts.scheme != "http":
                raise ValueError(f"the proxy does not accept {target}")  # noqa: TRY301 - the except below answers 403
            host = parts.hostname or ""
            address = await guard.resolve_public(host)
            connect = asyncio.open_connection(address, parts.port or 80)
            up_reader, upstream = await asyncio.wait_for(connect, 30)
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            else:
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                lines = [line for line in rest.split(b"\r\n") if line]
                lines = [line for line in lines if not line.lower().startswith(HOP_HEADERS)]
                start = f"{method} {path} {version}".encode()
                upstream.write(b"\r\n".join([start, *lines, b"Connection: close", b"", b""]))
            pipes = [asyncio.create_task(_pipe(reader, upstream))]
            pipes.append(asyncio.create_task(_pipe(up_reader, writer, MAX_BODY_BYTES)))
            # The exchange ends when one side closes.
            _, pending = await asyncio.wait(pipes, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
        except Exception:  # noqa: BLE001 - any failure gives a 403 or closes the connection
            # A private, unknown, or bad target gets 403. The browser cannot reach it.
            if upstream is None:
                with contextlib.suppress(Exception):
                    writer.write(REFUSED)
                    await writer.drain()
        finally:
            for stream in (writer, upstream):
                if stream is not None:
                    stream.close()


async def _pipe(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, limit: int | None = None
) -> None:
    """Copy the bytes until a side closes. Stop before the copy passes `limit` bytes."""
    sent = 0
    with contextlib.suppress(Exception):
        while data := await reader.read(65536):
            sent += len(data)
            if limit is not None and sent > limit:
                return
            writer.write(data)
            await writer.drain()
