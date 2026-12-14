"""The admin API: keys, proxies, log, and playground (PRD T-051 to T-054)."""

import hashlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fixtures.forward_proxy import ForwardProxy

from pyscrap import db, owner, proxies
from pyscrap.admin import proxies as proxies_api
from pyscrap.config import settings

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
    assert (row["prefix"], row["used"], row["monthly_quota"], row["revoked_at"]) == (
        key[:8],
        1,
        100,
        None,
    )
    assert admin.post(f"/admin/api/keys/{key_id}/revoke").status_code == 204
    assert admin.get("/admin/api/keys").json()[0]["revoked_at"] is not None
    missing = admin.post("/admin/api/keys/99/revoke")
    assert (missing.status_code, missing.json()["message"]) == (404, "No key has the id 99.")
    assert admin.post("/admin/api/keys", json={"name": " "}).json()["field"] == "name"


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
    assert (edited.json()["label"], edited.json()["country"], edited.json()["enabled"]) == (
        "b",
        "us",
        False,
    )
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
