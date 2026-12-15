"""The admin API: keys, proxies, log, and playground (PRD T-051 to T-054)."""

import hashlib
import threading
import time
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
    assert key not in listed.text and hashlib.sha256(key.encode()).hexdigest() not in listed.text
    [row] = listed.json()
    fields = [row[k] for k in ("prefix", "used", "monthly_quota", "revoked_at")]
    assert fields == [key[:8], 1, 100, None]
    assert admin.post(f"/admin/api/keys/{key_id}/revoke").status_code == 204
    assert admin.get("/admin/api/keys").json()[0]["revoked_at"] is not None
    missing = admin.post("/admin/api/keys/99/revoke")
    assert (missing.status_code, missing.json()["message"]) == (404, "No key has the id 99.")
    assert admin.post("/admin/api/keys", json={"name": " "}).json()["field"] == "name"
    assert admin.post("/admin/api/keys/-1/revoke").status_code == 422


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
    edited = admin.put(path, json={"label": "b", "country": "US", "enabled": False})
    assert [edited.json()[k] for k in ("label", "country", "enabled")] == ["b", "us", False]
    bad = admin.post("/admin/api/proxies", json={"label": "c", "url": f"ftp://u:{PASSWORD}@h"})
    assert (bad.status_code, bad.json()["field"]) == (400, "url")
    listed = admin.get("/admin/api/proxies")
    assert all(PASSWORD not in r.text for r in (added, edited, bad, listed))
    assert [admin.delete(path).status_code, admin.delete(path).status_code] == [204, 404]


@pytest.mark.parametrize(
    "case, result",
    [
        ("ok", (True, "203.0.113.7", None)),
        ("wrong password", (False, None, "Proxy authentication failed")),
        ("closed port", (False, None, "Connection refused")),
        ("slow", (False, None, "Timed out after 0.2 s")),
    ],
)
def test_a_proxy_test_stores_ok_the_exit_ip_or_a_reason(
    admin, forward_proxy, check_url, monkeypatch, case, result
):
    port = 1 if case == "closed port" else forward_proxy.port
    url = f"http://proxyuser:{PASSWORD}@127.0.0.1:{port}"
    forward_proxy.wrong_password = case == "wrong password"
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


@pytest.mark.parametrize(
    "text, reason",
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


def test_log_pages_have_no_duplicate_when_rows_arrive_and_filters_work(admin):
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


SEARCH = "SEARCH request_log USING INDEX "


@pytest.mark.parametrize(
    "filters, plan",
    [
        ({"errors": True}, "SCAN request_log USING INDEX request_log_err"),
        ({"label": "a", "host": "b"}, SEARCH + "request_log_host (host=?)"),
        ({"label": "a", "errors": True}, SEARCH + "request_log_label (key_label=?)"),
    ],
)
def test_the_log_sql_uses_the_pinned_index(database, filters, plan):
    sql, args = log.query(**filters)
    conn = db.connect(database.path)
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
    assert "Hello fixture" in run.json()["body"] and run.json()["duration_ms"] >= 0
    assert run.json()["headers"]["spb-initial-status-code"] == "200"
    binary = admin.post(
        "/admin/api/playground", json={"url": f"{target.url}/binary", "render_js": "0"}
    )
    assert binary.json()["binary"] and binary.json()["body"].startswith("The target sent 256 bytes")
    refused = admin.post(
        "/admin/api/playground", json={"url": "https://example.com", "screenshot": True}
    )
    assert (refused.status_code, refused.json()["message"]) == (
        400,
        "screenshot is not supported by this server",
    )
    admin.portal.call(requestlog.drain)
    assert len(admin.get("/admin/api/log", params={"label": "playground"}).json()["rows"]) == 2
    conn = db.connect(settings().db_path)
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
