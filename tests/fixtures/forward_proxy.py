"""A forward proxy for tests: HTTP CONNECT, absolute-form HTTP, and Basic auth.

It connects every host to 127.0.0.1, so a test can use any host name.
`hits` counts the requests with the right credentials.
When `wrong_password` is True, each request gets 407.
"""

import base64
import contextlib
import socket
import socketserver
import threading
from urllib.parse import urlsplit

DENIED = (
    b"HTTP/1.1 407 Proxy Authentication Required\r\n"
    b'Proxy-Authenticate: Basic realm="test"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n'
)


class ForwardProxy:
    def __init__(self, username: str = "proxyuser", password: str = "proxy-pw-S3CRET") -> None:
        self.username, self.password = username, password
        self.wrong_password = False
        self.hits = 0
        self.targets: list[str] = []
        proxy = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                proxy._handle(self.connection, self.rfile)

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://{self.username}:{self.password}@127.0.0.1:{self.port}"

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _authorized(self, headers: list[bytes]) -> bool:
        token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        expected = f"proxy-authorization: basic {token.lower()}"
        sent = [h.decode("latin-1").strip().lower() for h in headers]
        return not self.wrong_password and expected in sent

    def _handle(self, client: socket.socket, rfile) -> None:
        lines = []
        while (line := rfile.readline()) not in (b"\r\n", b""):
            lines.append(line)
        if not lines:
            return
        if not self._authorized(lines[1:]):
            client.sendall(DENIED)
            return
        method, target, version = lines[0].decode("latin-1").split()
        self.hits += 1
        self.targets.append(target)
        parts = urlsplit("//" + target if method == "CONNECT" else target)
        with socket.create_connection(("127.0.0.1", parts.port or 80), timeout=30) as upstream:
            if method == "CONNECT":
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            else:
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                hop = (b"proxy-", b"connection")
                kept = [h for h in lines[1:] if not h.lower().startswith(hop)]
                start = f"{method} {path} {version}\r\n".encode()
                upstream.sendall(start + b"".join(kept) + b"Connection: close\r\n\r\n")
            threading.Thread(target=_pipe, args=(client, upstream), daemon=True).start()
            _pipe(upstream, client)


def _pipe(source: socket.socket, sink: socket.socket) -> None:
    with contextlib.suppress(OSError):
        while data := source.recv(65536):
            sink.sendall(data)
    with contextlib.suppress(OSError):
        sink.shutdown(socket.SHUT_WR)
