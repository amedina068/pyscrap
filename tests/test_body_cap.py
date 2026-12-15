"""The plain HTTP fetch stops a target body that is larger than MAX_BODY_BYTES (T-098)."""

import gzip
import select
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pyscrap import db, fetch, keys, requestlog

CHUNK = 256 * 1024
MESSAGE = "The target could not be read: the target sent more than 50 MB"


class BigServer:
    """Streams MAX_BODY_BYTES + 1 MB with chunked encoding and no Content-Length.

    Past the cap, the server waits for the client to close before each chunk.
    Thus `sent` is the most body bytes that the client can have read.
    """

    def __init__(self) -> None:
        self.sent = 0
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                if self.path == "/gzip":
                    self._send_gzip()
                    return
                self.send_response(302 if self.path == "/redirect" else 200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Transfer-Encoding", "chunked")
                if self.path == "/redirect":
                    self.send_header("Location", "/big")
                self.end_headers()
                data = b"a" * CHUNK
                try:
                    while server.sent < fetch.MAX_BODY_BYTES + 1024 * 1024:
                        if server.sent > fetch.MAX_BODY_BYTES and self._client_closed():
                            return
                        self.wfile.write(b"%x\r\n%s\r\n" % (CHUNK, data))
                        server.sent += CHUNK
                    self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    return

            def _send_gzip(self) -> None:
                """A small gzip body that decodes to two times the cap."""
                body = gzip.compress(bytes(2 * fetch.MAX_BODY_BYTES))
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _client_closed(self) -> bool:
                readable, _, _ = select.select([self.connection], [], [], 2)
                return bool(readable)

            def log_message(self, *args) -> None:
                pass

        return Handler


@pytest.fixture
def big():
    server = BigServer()
    yield server
    server.stop()


def test_a_big_chunked_body_is_a_500_with_a_log_row_and_no_usage(app_client, database, big):
    conn = db.connect(database.path)
    key = keys.create(conn, "a")["key"]
    params = {"api_key": key, "url": f"{big.url}/big", "render_js": "false"}
    response = app_client.get("/api/v1/", params=params)
    app_client.portal.call(requestlog.drain)
    rows = conn.execute("SELECT status, kind FROM request_log").fetchall()
    usage = conn.execute("SELECT COALESCE(SUM(count), 0) FROM key_usage").fetchone()[0]
    conn.close()
    assert (response.status_code, response.json()) == (500, {"message": MESSAGE})
    assert big.sent <= fetch.MAX_BODY_BYTES + CHUNK
    assert rows == [(500, "target_error")]
    assert usage == 0


async def test_a_redirect_hop_counts(big):
    with pytest.raises(fetch.FetchError, match="the target sent more than 50 MB"):
        await fetch.fetch_http(f"{big.url}/redirect", {}, timeout=60)
    assert big.sent <= fetch.MAX_BODY_BYTES + CHUNK


async def test_the_cap_counts_the_decoded_gzip_body(big, monkeypatch):
    # A later libcurl that counts the wire bytes fails this test.
    monkeypatch.setattr(fetch, "MAX_BODY_BYTES", fetch.MB)
    with pytest.raises(fetch.FetchError, match="the target sent more than 1 MB"):
        await fetch.fetch_http(f"{big.url}/gzip", {}, timeout=60)
