"""The admin API inputs: the log host filter, the proxy country and the status codes."""

import pytest

from pyscrap import db, owner, requestlog
from pyscrap.config import settings

URL = "http://proxyuser:proxy-pw-S3CRET@127.0.0.1:3128"
ROW = {"created_at": "2026-01-15T12:00:00Z", "key_id": None, "key_label": "env:1"}
ROW |= {"host": "example.com", "url": "https://example.com/", "render_js": 0}
ROW |= {"transport": "http", "proxy_id": None, "status": 200, "kind": "ok"}
ROW |= {"duration_ms": 5, "bytes": 10, "error": None}


@pytest.fixture
def admin(app_client):
    """An app client with an owner and a session. Each request sends the Origin."""
    app_client.headers.update({"origin": "http://testserver"})
    body = {"token": owner.new_token(settings().data_dir), "password": "twelve chars"}
    assert app_client.post("/admin/api/setup", json=body).status_code == 204
    return app_client


@pytest.mark.parametrize(
    "host",
    [
        "Example.com",
        "EXAMPLE.COM",
        " example.com ",
        "https://example.com/",
        "https://Example.com:8443/path?q=1",
        "example.com.",
        "example.com/",
    ],
)
def test_the_log_host_filter_finds_the_host_in_any_form(admin, host):
    conn = db.connect(settings().db_path)
    rows = [ROW, {**ROW, "host": "other.example.org"}, ROW]
    conn.executemany(requestlog.INSERT, [[r[c] for c in requestlog.COLUMNS] for r in rows])
    conn.commit()
    conn.close()
    ids = [r["id"] for r in admin.get("/admin/api/log", params={"host": host}).json()["rows"]]
    assert ids == [3, 1]


@pytest.mark.parametrize("country", ["1a", "usa", "u", ""])
def test_a_bad_proxy_country_gives_422_with_plain_text(admin, country):
    bad = admin.post("/admin/api/proxies", json={"label": "a", "url": URL, "country": country})
    message = {"message": "Use two letters, for example us.", "field": "country"}
    assert (bad.status_code, bad.json()) == (422, message)


def test_a_good_proxy_country_is_stored_in_lowercase(admin):
    added = admin.post("/admin/api/proxies", json={"label": "a", "url": URL, "country": " US "})
    assert (added.status_code, added.json()["country"]) == (201, "us")


def test_a_bad_proxy_url_gives_422_with_the_same_message(admin):
    message = {"message": "The proxy URL must start with http:// or https://", "field": "url"}
    added = admin.post("/admin/api/proxies", json={"label": "a", "url": "ftp://u:p@h"})
    assert (added.status_code, added.json()) == (422, message)
    proxy_id = admin.post("/admin/api/proxies", json={"label": "a", "url": URL}).json()["id"]
    edited = admin.put(f"/admin/api/proxies/{proxy_id}", json={"label": "a", "url": "ftp://h"})
    assert (edited.status_code, edited.json()) == (422, message)


@pytest.mark.parametrize(
    ("label", "message"),
    [
        ("", "Type a label."),
        ("   ", "Type a label."),
        ("x" * 101, "Use 100 characters or fewer."),
        ("a\x07b", "Remove the control and invisible characters from the label."),
        ("a\u202eb", "Remove the control and invisible characters from the label."),
        ("a\u200bb", "Remove the control and invisible characters from the label."),
    ],
)
def test_a_bad_proxy_label_gives_422_with_plain_text(admin, label, message):
    bad = admin.post("/admin/api/proxies", json={"label": label, "url": URL})
    assert (bad.status_code, bad.json()) == (422, {"message": message, "field": "label"})
    proxy_id = admin.post("/admin/api/proxies", json={"label": "a", "url": URL}).json()["id"]
    edited = admin.put(f"/admin/api/proxies/{proxy_id}", json={"label": label})
    assert (edited.status_code, edited.json()) == (422, {"message": message, "field": "label"})


def test_a_proxy_label_of_100_characters_is_stored(admin):
    added = admin.post("/admin/api/proxies", json={"label": "x" * 100, "url": URL})
    assert (added.status_code, added.json()["label"]) == (201, "x" * 100)
