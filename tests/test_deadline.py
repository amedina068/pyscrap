"""One request deadline covers the Chromium attempt and the Camoufox fallback."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
from fixtures.target import CHALLENGE

from pyscrap import cloudflare, fetch
from pyscrap.app import create_app


class SlowChallenge(BaseHTTPRequestHandler):
    """Wait `s` seconds, then send a challenge. Other paths answer 404 at once."""

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        if parts.path == "/":
            time.sleep(float(parse_qs(parts.query)["s"][0]))
            self.send_response(403)
            body = CHALLENGE
        else:
            self.send_response(404)
            body = b""
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def slow_challenge():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), SlowChallenge)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/"
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.browser
def test_a_challenge_fallback_ends_at_the_request_deadline(slow_challenge):
    params = {"api_key": TEST_KEY, "url": slow_challenge + "?s=1.5", "timeout": "3000"}
    with TestClient(create_app()) as client:
        # Launch both browsers first, so a cold launch does not count.
        client.portal.call(fetch._get_browser)
        client.portal.call(cloudflare._get_browser)
        started = time.monotonic()
        response = client.get("/api/v1/", params=params)
        took = time.monotonic() - started
    assert response.status_code == 500
    assert took <= 5, f"the request took {took:.1f} s"


@pytest.mark.browser
def test_a_slow_page_in_camoufox_is_a_challenge_that_did_not_finish(slow_challenge):
    cloudflare.mark_stealth_host("127.0.0.1")
    params = {"api_key": TEST_KEY, "url": slow_challenge + "?s=10", "timeout": "5000"}
    with TestClient(create_app()) as client:
        client.portal.call(cloudflare._get_browser)
        response = client.get("/api/v1/", params=params)
    assert response.json() == {"message": "The Cloudflare challenge did not finish"}
