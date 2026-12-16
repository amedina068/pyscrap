"""Forwarded headers go only to the target host."""

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
from fixtures.target import TargetServer

from pyscrap import cloudflare, fetch, guard
from pyscrap.app import create_app
from pyscrap.config import settings

FORWARDED = {"Spb-Authorization": "Bearer secret", "Spb-X-Trace": "t1"}


@pytest.fixture
def other():
    """A second target. It has another port, so it is another host."""
    server = TargetServer().start()
    yield server
    server.stop()


@pytest.fixture
def guard_on(monkeypatch):
    """Turn the guard on. It takes 127.0.0.1 as public, and 127.0.0.2 as private.

    Chromium and curl resolve *.localhost to 127.0.0.1, where the targets run. Chromium
    refuses a loopback script on a page that the route fulfilled, unless the egress proxy
    sends both. Return a function that gives the URL of a server under a host name.
    """
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()
    answers = {"site.localhost": ["127.0.0.1"], "cdn.localhost": ["127.0.0.1"]}
    answers["lan.localhost"] = ["127.0.0.2"]

    async def resolve(host: str) -> list[str]:
        if host not in answers:
            raise socket.gaierror(f"unknown host {host}")
        return answers[host]

    monkeypatch.setattr(guard, "resolve", resolve)
    monkeypatch.setattr(guard, "is_global", lambda addresses: addresses == ["127.0.0.1"])
    return lambda server, name: server.url.replace("127.0.0.1", f"{name}.localhost")


def scrape(url: str, render_js: str, headers: dict[str, str] = FORWARDED, **extra: str):
    params = {"api_key": TEST_KEY, "url": url, "render_js": render_js, "forward_headers": "true"}
    params |= extra
    with TestClient(create_app()) as client:
        return client.get("/api/v1/", params=params, headers=headers)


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
    assert "authorization" not in hop
    assert "x-trace" not in hop


@pytest.mark.parametrize(
    ("url", "same"),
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
def test_a_page_sends_the_forwarded_headers_only_to_the_target_host(
    target, other, browser, request
):
    site, cdn = target.url, other.url
    if browser == "camoufox":
        cloudflare.mark_stealth_host("127.0.0.1")
    else:
        url_of = request.getfixturevalue("guard_on")
        site, cdn = url_of(target, "site"), url_of(other, "cdn")
    response = scrape(f"{site}/embed?src={cdn}/script.js", "true")
    assert response.status_code == 200
    [script] = sent(other, "/script.js")
    assert "authorization" not in script
    assert "x-trace" not in script
    [page] = sent(target, "/embed")
    # Camoufox runs no Playwright route while its service workers are off, so it forwards nothing.
    expected = (None, None) if browser == "camoufox" else ("Bearer secret", "t1")
    assert (page.get("authorization"), page.get("x-trace")) == expected


@pytest.mark.browser
def test_a_browser_redirect_to_another_host_drops_the_forwarded_headers(target, other):
    assert scrape(f"{target.url}/redirect?to={other.url}/html", "true").status_code == 200
    [first] = sent(target, "/redirect")
    assert (first["authorization"], first["x-trace"]) == ("Bearer secret", "t1")
    [hop] = sent(other, "/html")
    assert "authorization" not in hop
    assert "x-trace" not in hop


MODES = ["false", pytest.param("true", marks=pytest.mark.browser)]


@pytest.mark.parametrize("render_js", MODES)
def test_routing_and_framing_headers_are_not_forwarded(target, render_js):
    names = ["Host", "Content-Length", "Transfer-Encoding", "Connection", "Keep-Alive", "TE"]
    names += ["Trailer", "Upgrade", "Proxy-Authorization", "Proxy-Connection"]
    values = {"Content-Length": "50", "Transfer-Encoding": "chunked", "TE": "trailers"}
    hop = {f"Spb-{name}": values.get(name, "evil.example") for name in names}
    response = scrape(f"{target.url}/html", render_js, {**hop, "Spb-X-Trace": "t1"})
    assert response.status_code == 200
    [page] = sent(target, "/html")
    assert page["host"] == target.url.removeprefix("http://")
    assert page["x-trace"] == "t1"
    assert "evil.example" not in page.values()
    assert not {"proxy-authorization", "proxy-connection", "trailer"} & page.keys()


@pytest.mark.parametrize("render_js", MODES)
def test_a_forwarded_cookie_reaches_only_the_target_origin(target, other, render_js, guard_on):
    url = f"{guard_on(target, 'site')}/embed?src={guard_on(other, 'cdn')}/script.js"
    assert scrape(url, render_js, {"Spb-Cookie": "a=b"}).status_code == 200
    [page] = sent(target, "/embed")
    assert page["cookie"] == "a=b"
    scripts = sent(other, "/script.js")
    assert len(scripts) == (render_js == "true")
    assert all("cookie" not in hit for hit in scripts)


@pytest.mark.browser
def test_a_redirect_to_a_private_listener_is_refused(target, other, guard_on):
    # curl sends the first hop. Chromium sends the redirect hop through the egress proxy.
    url = f"{guard_on(target, 'site')}/redirect?to={guard_on(other, 'lan')}/html"
    response = scrape(url, "true")
    assert other.requests == []
    assert response.status_code == 500
    [first] = sent(target, "/redirect")
    assert first["authorization"] == "Bearer secret"


@pytest.mark.browser
def test_a_browser_redirect_on_the_same_origin_drops_the_forwarded_headers(target):
    assert scrape(f"{target.url}/redirect?to=/html", "true").status_code == 200
    [first] = sent(target, "/redirect")
    assert first["authorization"] == "Bearer secret"
    [page] = sent(target, "/html")
    assert "authorization" not in page
    assert "x-trace" not in page


@pytest.mark.browser
def test_camoufox_sends_no_forwarded_header_to_a_redirect_host(target, other):
    cloudflare.mark_stealth_host("127.0.0.1")
    assert scrape(f"{target.url}/redirect?to={other.url}/html", "true").status_code == 200
    [hop] = sent(other, "/html")
    assert "authorization" not in hop
    assert "x-trace" not in hop


@pytest.fixture
def form():
    """Serves a form at / that posts itself to /echo. /echo shows the body that it got."""
    posts: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            page = b'<form method="post" action="/echo"><input name="a" value="b c"></form>'
            self._send(page + b"<script>document.forms[0].submit()</script>")

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            posts.append({"body": body, "headers": {k.lower(): v for k, v in self.headers.items()}})
            self._send(b'<p id="echo">' + body + b"</p>")

        def _send(self, body: bytes) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", posts
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.browser
def test_a_form_post_to_the_target_origin_keeps_its_body(form):
    url, posts = form
    response = scrape(f"{url}/", "true", wait_for="#echo")
    assert response.status_code == 200
    assert "a=b+c" in response.text
    [post] = posts
    assert (post["body"], post["headers"]["authorization"]) == (b"a=b+c", "Bearer secret")


@pytest.mark.browser
def test_a_page_cannot_hold_the_curl_slots_of_plain_requests(target, monkeypatch):
    monkeypatch.setenv("PYSCRAP_HTTP_CONCURRENCY", "4")
    settings.cache_clear()
    running = []
    send = fetch._send

    async def counted(*args, **kwargs):
        running.append(1)
        try:
            return await send(*args, **kwargs)
        finally:
            running.pop()

    monkeypatch.setattr(fetch, "_send", counted)
    script = quote("data:text/javascript,for(let i=0;i<12;i++)fetch('/hold?'+i)", safe="")
    params = {"api_key": TEST_KEY, "forward_headers": "true"}
    with TestClient(create_app()) as client:
        page = {"url": f"{target.url}/embed?src={script}", "wait": "500"}
        assert client.get("/api/v1/", params=params | page, headers=FORWARDED).status_code == 200
        assert running == []  # The page closed, so no curl request of the page runs.
        plain = {"url": f"{target.url}/html", "render_js": "false", "timeout": "3000"}
        assert client.get("/api/v1/", params=params | plain).status_code == 200


async def test_a_clearance_keeps_only_the_cloudflare_cookies():
    names = ["cf_clearance", "__cf_bm", "cf_chl_rc_m", "session", "cf_session"]
    cookies = [{"name": n, "value": "v", "domain": ".example.com", "expires": -1} for n in names]

    class Context:
        async def cookies(self, url):
            return cookies

    await cloudflare._keep_cookies(Context(), "https://example.com/", "UA", cloudflare.DIRECT)
    kept = cloudflare.clearance_for("example.com")
    assert sorted(kept.cookies) == ["__cf_bm", "cf_chl_rc_m", "cf_clearance"]


@pytest.mark.browser
def test_the_route_keeps_the_body_cap_and_the_deadline(target, monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BODY_BYTES", 100)
    params = {"api_key": TEST_KEY, "render_js": "true", "forward_headers": "true"}
    with TestClient(create_app()) as client:  # The first request also starts the browser.
        big = client.get(
            "/api/v1/", params={**params, "url": f"{target.url}/html"}, headers=FORWARDED
        )
        params |= {"url": f"{target.url}/hold", "timeout": "1500"}
        slow = client.get("/api/v1/", params=params, headers=FORWARDED)
    assert (big.status_code, slow.status_code) == (500, 500)
    assert big.json()["message"].endswith("the target sent more than 0 MB")
    assert slow.json()["message"] == "The target did not answer in 1.5 s"
