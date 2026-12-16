"""The admin API: keys, proxies, log, and playground."""

import hashlib
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock

import pytest
from fastapi.responses import Response
from fixtures.forward_proxy import ForwardProxy

from pyscrap import db, fetch, owner, proxies, requestlog
from pyscrap.admin import log, playground
from pyscrap.admin import proxies as proxies_api
from pyscrap.config import settings
from pyscrap.scrape import Outcome

ORIGIN = {"origin": "http://testserver"}
PASSWORD = "proxy-pw-S3CRET"
URL = f"http://proxyuser:{PASSWORD}@127.0.0.1:3128"


@pytest.fixture
def admin(app_client):
    """An app client with an owner and a session. Each request sends the Origin."""
    app_client.headers.update(ORIGIN)
    body = {"token": owner.new_token(settings().data_dir), "password": "twelve chars"}
    assert app_client.post("/admin/api/setup", json=body).status_code == 204
    return app_client


def test_keys_show_the_prefix_and_usage_never_the_hash(admin):
    new = {"name": "crawler", "monthly_quota": 100, "max_concurrency": 2}
    created = admin.post("/admin/api/keys", json=new)
    assert created.status_code == 201
    key, key_id = created.json()["key"], created.json()["id"]
    admin.portal.call(db.add_usage, admin.app.state.db, key_id)
    listed = admin.get("/admin/api/keys")
    assert key not in listed.text
    assert hashlib.sha256(key.encode()).hexdigest() not in listed.text
    [row] = listed.json()
    fields = [row[k] for k in ("prefix", "used", "monthly_quota", "revoked_at")]
    assert fields == [key[:8], 1, 100, None]
    assert admin.post(f"/admin/api/keys/{key_id}/revoke").status_code == 204
    assert admin.get("/admin/api/keys").json()[0]["revoked_at"] is not None
    missing = admin.post("/admin/api/keys/99/revoke")
    assert (missing.status_code, missing.json()["message"]) == (404, "No key has the id 99.")
    assert admin.post("/admin/api/keys/-1/revoke").status_code == 422


HIDDEN = "Remove the control and invisible characters from the name."
NUMBER = "Use a whole number above 0, or leave it empty."


@pytest.mark.parametrize(
    ("body", "message", "field"),
    [
        ({"name": "   "}, "Type a name.", "name"),
        ({"name": "x" * 101}, "Use 100 characters or fewer.", "name"),
        ({"name": "playground\u200b"}, HIDDEN, "name"),
        ({"name": "\u202eexe.png"}, HIDDEN, "name"),
        ({"name": "PLAYGROUND"}, "The log uses this name. Use another name.", "name"),
        ({"name": "env:1"}, "The log uses this name. Use another name.", "name"),
        ({"name": "a", "monthly_quota": 0}, NUMBER, "monthly_quota"),
        ({"name": "a", "monthly_quota": 99999999999999999999}, NUMBER, "monthly_quota"),
        ({"name": "a", "max_concurrency": "9" * 5000}, NUMBER, "max_concurrency"),
        ({"name": "a", "max_concurrency": "two"}, NUMBER, "max_concurrency"),
    ],
)
def test_a_bad_key_gets_the_plain_text_of_its_field(admin, body, message, field):
    answer = admin.post("/admin/api/keys", json=body)
    assert (answer.status_code, answer.json()) == (422, {"message": message, "field": field})
    assert admin.get("/admin/api/keys").json() == []


@pytest.fixture
def forward_proxy():
    proxies._fernet.cache_clear()
    server = ForwardProxy()
    yield server
    server.stop()


@pytest.fixture
def check_url(monkeypatch):
    """The proxy check URL. It answers like ipify. /slow answers after 1 s."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            time.sleep(1 if self.path == "/slow" else 0)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ip": "203.0.113.7"}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("PYSCRAP_PROXY_CHECK_URL", url)
    settings.cache_clear()
    yield url
    server.shutdown()
    server.server_close()


def test_proxy_answers_show_display_and_never_the_password(admin, forward_proxy):
    added = admin.post("/admin/api/proxies", json={"label": "a", "url": forward_proxy.url})
    assert added.json()["display"] == f"http://proxyuser:***@127.0.0.1:{forward_proxy.port}"
    path = f"/admin/api/proxies/{added.json()['id']}"
    edited = admin.put(path, json={"label": " b ", "country": "US", "enabled": False})
    assert [edited.json()[k] for k in ("label", "country", "enabled")] == ["b", "us", False]
    bad = admin.post("/admin/api/proxies", json={"label": "c", "url": f"ftp://u:{PASSWORD}@h"})
    assert (bad.status_code, bad.json()["field"]) == (422, "url")
    listed = admin.get("/admin/api/proxies")
    assert all(PASSWORD not in r.text for r in (added, edited, bad, listed))
    for body, field in (
        ({"label": "a\x07b"}, "label"),
        ({"label": "a", "country": "usa"}, "country"),
    ):
        assert admin.post("/admin/api/proxies", json=body | {"url": URL}).json()["field"] == field
    with closing(db.connect(settings().db_path)) as conn:
        conn.execute("UPDATE proxies SET url_encrypted = x'00'")
    unreadable = admin.post(f"{path}/test")
    assert (unreadable.status_code, unreadable.json()["message"]) == (409, proxies.UNREADABLE)
    assert [admin.delete(path).status_code, admin.delete(path).status_code] == [204, 404]


@pytest.mark.parametrize(
    ("case", "result"),
    [
        ("ok", (True, "203.0.113.7", None)),
        ("wrong password", (False, None, "Proxy authentication failed")),
        ("https wrong password", (False, None, "Proxy authentication failed")),
        ("closed port", (False, None, "Connection refused")),
        ("slow", (False, None, "Timed out after 0.2 s")),
    ],
)
def test_a_proxy_test_stores_ok_the_exit_ip_or_a_reason(
    admin, forward_proxy, check_url, monkeypatch, case, result
):
    port = 1 if case == "closed port" else forward_proxy.port
    url = f"http://proxyuser:{PASSWORD}@127.0.0.1:{port}"
    forward_proxy.wrong_password = "wrong password" in case
    if case.startswith("https"):  # curl sends CONNECT, and the proxy answers 407.
        monkeypatch.setenv("PYSCRAP_PROXY_CHECK_URL", check_url.replace("http:", "https:"))
        settings.cache_clear()
    if case == "slow":
        monkeypatch.setattr(proxies_api, "CHECK_TIMEOUT", 0.2)
        monkeypatch.setenv("PYSCRAP_PROXY_CHECK_URL", f"{check_url}/slow")
        settings.cache_clear()
    proxy_id = admin.post("/admin/api/proxies", json={"label": "a", "url": url}).json()["id"]
    tested = admin.post(f"/admin/api/proxies/{proxy_id}/test")
    assert (tested.json()["ok"], tested.json()["exit_ip"], tested.json()["reason"]) == result
    assert PASSWORD not in tested.text
    [row] = admin.get("/admin/api/proxies").json()
    assert (row["last_check_ok"], row["last_exit_ip"], row["last_check_error"]) == result
    assert row["last_check_latency_ms"] == tested.json()["latency_ms"]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("curl: (7) Failed to connect to 127.0.0.1 port 40712", "Connection refused"),
        ("curl: (7) CONNECT tunnel failed, response 407.", "Proxy authentication failed"),
    ],
)
async def test_the_curl_text_gives_the_reason(monkeypatch, text, reason):
    monkeypatch.setattr(fetch, "fetch_http", AsyncMock(side_effect=fetch.FetchError(text)))
    assert await proxies_api._check(None, "http://example.com") == (None, reason)


ROW = {
    "created_at": "2026-01-15T12:00:00Z",
    "key_id": None,
    "key_label": "env:1",
    "host": "example.com",
}
ROW |= {"url": "https://example.com/", "render_js": 0, "transport": "http", "proxy_id": None}
ROW |= {"status": 200, "kind": "ok", "duration_ms": 5, "bytes": 10, "error": None}


def test_log_pages_have_no_duplicate_when_rows_arrive_and_filters_work(admin, monkeypatch):
    conn = db.connect(settings().db_path)

    def add(n: int, **changes) -> None:
        conn.executemany(
            requestlog.INSERT, [[{**ROW, **changes}[c] for c in requestlog.COLUMNS]] * n
        )

    add(60)
    first = admin.get("/admin/api/log").json()
    add(5)
    second = admin.get("/admin/api/log", params={"before": first["next_before"]}).json()
    assert [r["id"] for r in first["rows"] + second["rows"]] == list(range(60, 0, -1))
    assert second["next_before"] is None
    add(1, key_label="playground", host="a.example.com", status=500, kind="target_error")
    for params in ({"label": "playground"}, {"host": "a.example.com"}, {"errors": 1}):
        assert [r["id"] for r in admin.get("/admin/api/log", params=params).json()["rows"]] == [66]
    admin.post("/admin/api/keys", json={"name": "crawler"})
    assert admin.get("/admin/api/log/labels").json() == ["crawler", "env:1", "playground"]
    monkeypatch.setattr(log, "WINDOW", 10)  # A combined filter reads ids 57 to 66, then stops.
    empty = admin.get("/admin/api/log", params={"label": "x", "errors": 1}).json()
    assert (empty["rows"], empty["next_before"]) == ([], 57)
    last = admin.get("/admin/api/log", params={"label": "x", "host": "y", "before": 5}).json()
    assert (last["rows"], last["next_before"]) == ([], None)
    conn.close()


def test_a_combined_filter_walks_every_window_and_returns_each_match_once(admin):
    hit = {**ROW, "key_label": "x", "status": 500, "kind": "target_error"}
    rows = (
        [(hit if n in (50, 150_050) else ROW)[c] for c in requestlog.COLUMNS]
        for n in range(1, 250_001)
    )
    conn = db.connect(settings().db_path)
    conn.execute("BEGIN")
    conn.executemany(requestlog.INSERT, rows)
    conn.execute("COMMIT")
    conn.close()
    found, params = [], {"label": "x", "errors": 1}
    for _ in range(5):  # Three windows of 100,000 ids. The walk must end before five pages.
        page = admin.get("/admin/api/log", params=params).json()
        found += [r["id"] for r in page["rows"]]
        if page["next_before"] is None:
            break
        params["before"] = page["next_before"]
    assert (found, page["next_before"]) == ([150_050, 50], None)


SEARCH = "SEARCH request_log USING INDEX "
WINDOW = {"before": 101, "floor": 1}
IN = " AND id>? AND id<?)"  # The scan stays in the id window.


@pytest.mark.parametrize(
    ("filters", "plan"),
    [
        ({"errors": True}, "SCAN request_log USING INDEX request_log_err"),
        ({"label": "a"}, SEARCH + "request_log_label (key_label=?)"),
        ({"host": "b"}, SEARCH + "request_log_host (host=?)"),
        ({"label": "a", "host": "b", **WINDOW}, SEARCH + "request_log_host (host=?" + IN),
        ({"label": "a", "errors": True, **WINDOW}, SEARCH + "request_log_label (key_label=?" + IN),
        ({"host": "b", "errors": True, **WINDOW}, SEARCH + "request_log_host (host=?" + IN),
        (
            {"label": "a", "host": "b", "errors": True, **WINDOW},
            SEARCH + "request_log_host (host=?" + IN,
        ),
    ],
)
def test_the_log_sql_uses_the_pinned_index(database, filters, plan):
    sql, args = log.query(**filters)
    with closing(db.connect(database.path)) as conn:
        assert [row[3] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}", args)] == [plan]


def test_the_playground_scrapes_with_its_label_and_no_usage(admin, target, monkeypatch):
    run = admin.post(
        "/admin/api/playground", json={"url": f"{target.url}/html", "render_js": False}
    )
    assert (run.json()["status"], run.json()["binary"], run.json()["truncated"]) == (
        200,
        False,
        False,
    )
    assert "Hello fixture" in run.json()["body"]
    assert run.json()["duration_ms"] >= 0
    assert run.json()["headers"]["spb-initial-status-code"] == "200"
    binary = admin.post(
        "/admin/api/playground", json={"url": f"{target.url}/binary", "render_js": "0"}
    )
    assert binary.json()["binary"]
    assert binary.json()["body"].startswith("The target sent 256 bytes")
    refused = admin.post(
        "/admin/api/playground", json={"url": "https://example.com", "screenshot": True}
    )
    assert (refused.status_code, refused.json()["message"]) == (
        400,
        "screenshot is not supported by this server",
    )
    admin.portal.call(requestlog.drain)
    assert len(admin.get("/admin/api/log", params={"label": "playground"}).json()["rows"]) == 2
    with closing(db.connect(settings().db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM key_usage").fetchone() == (0,)
    big = Outcome(Response(b"a" * 3_000_000, media_type="text/plain"), True, "ok", "http")
    monkeypatch.setattr(playground, "run_scrape", AsyncMock(return_value=big))
    cut = admin.post("/admin/api/playground", json={"url": "https://example.com"}).json()
    assert (len(cut["body"]), cut["truncated"]) == (playground.MAX_BODY, True)


def test_the_playground_keeps_the_ssrf_guard(admin, target, monkeypatch):
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()
    run = admin.post(
        "/admin/api/playground", json={"url": f"{target.url}/html", "render_js": False}
    )
    assert (run.json()["status"], target.requests) == (400, [])
