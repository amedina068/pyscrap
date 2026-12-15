"""A local target site for tests.

It is a real HTTP server on 127.0.0.1 in a thread, so curl_cffi and the
browsers can reach it. The tests run with allow_private=True.
"""

import html
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HTML = b"""<!doctype html>
<html><head><title>Fixture page</title>
<link rel="stylesheet" href="/style.css"></head>
<body>
<h1>Hello fixture</h1>
<p class="intro">A page for tests.</p>
<ul><li><a href="/p/1">One</a></li><li><a href="/p/2">Two</a></li></ul>
<script>
document.body.insertAdjacentHTML("beforeend", '<p id="js">rendered by js</p>');
setTimeout(() => document.body.insertAdjacentHTML("beforeend", '<p id="late">late</p>'), 500);
</script>
</body></html>
"""

# The shape of a Cloudflare managed challenge: status 403, the
# "Just a moment..." title, and a cf-chl marker.
CHALLENGE = b"""<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title>
<meta name="robots" content="noindex,nofollow"></head>
<body><div class="main-wrapper" role="main">
<h1>example.com</h1><p>Verifying you are human. This may take a few seconds.</p>
<div id="cf-chl-widget-a1b2c"></div>
<script src="/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1?ray=0"></script>
</div></body></html>
"""

BINARY = bytes(range(256))


class TargetServer:
    """Serves /html, /slow, /hold, /status/<n>, /binary, /redirect, /embed, and /challenge."""

    def __init__(self) -> None:
        self.hold = threading.Event()
        self.requests: list[dict] = []
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self) -> "TargetServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.hold.set()
        self._httpd.shutdown()
        self._httpd.server_close()

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                server.requests.append({"path": parts.path, "headers": dict(self.headers)})
                if parts.path == "/html":
                    self._send(200, HTML, "text/html; charset=utf-8")
                elif parts.path == "/slow":
                    time.sleep(float(query.get("s", ["2"])[0]))
                    self._send(200, HTML, "text/html; charset=utf-8")
                elif parts.path == "/hold":
                    # The test calls target.hold.set() to release the request.
                    server.hold.wait(timeout=30)
                    self._send(200, HTML, "text/html; charset=utf-8")
                elif parts.path.startswith("/status/"):
                    code = int(parts.path.rsplit("/", 1)[1])
                    self._send(code, f"status {code}".encode(), "text/plain")
                elif parts.path == "/binary":
                    self._send(200, BINARY, "application/octet-stream")
                elif parts.path == "/redirect":
                    self._send(302, b"", "text/plain", {"Location": query.get("to", ["/html"])[0]})
                elif parts.path == "/embed":
                    # A page that loads a script from the URL in `src`.
                    src = html.escape(query.get("src", [""])[0])
                    page = f'<!doctype html><script src="{src}"></script>'.encode()
                    self._send(200, page, "text/html; charset=utf-8")
                elif parts.path == "/challenge":
                    headers = {"Server": "cloudflare", "cf-mitigated": "challenge"}
                    self._send(403, CHALLENGE, "text/html; charset=UTF-8", headers)
                else:
                    self._send(404, b"not found", "text/plain")

            def _send(self, code: int, body: bytes, ctype: str, headers=None) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        return Handler
