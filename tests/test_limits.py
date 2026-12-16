import asyncio
import sqlite3
import threading
import time

import httpx
import pytest

from pyscrap import app as app_module
from pyscrap import db, keys
from pyscrap.config import settings

INVALID = {"message": "Invalid api_key"}


@pytest.fixture
def conn(database):
    """A second connection, like the CLI in another process."""
    conn = db.connect(database.path)
    yield conn
    conn.close()


def scrape(client, key, url, **params):
    return client.get(
        "/api/v1/", params={"api_key": key, "url": url, "render_js": "false", **params}
    )


def test_unknown_and_revoked_keys_get_the_same_401(app_client, conn, target):
    key = keys.create(conn, "a")
    assert scrape(app_client, key["key"], f"{target.url}/html").status_code == 200
    keys.revoke(conn, key["prefix"])
    revoked = scrape(app_client, key["key"], f"{target.url}/html")
    unknown = scrape(app_client, "psk_" + "x" * 32, f"{target.url}/html")
    assert revoked.status_code == unknown.status_code == 401
    assert revoked.json() == unknown.json() == INVALID
    assert scrape(app_client, "é", f"{target.url}/html").json() == INVALID


async def test_quota_after_a_valid_key_and_reset_each_utc_month(
    app_client, conn, database, target, frozen_clock
):
    key = keys.create(conn, "a", quota=2)
    for _ in range(2):
        await db.add_usage(database, key["id"])
    url = f"{target.url}/html"
    assert scrape(app_client, key["key"], url).json() == {
        "message": "Monthly API calls limit reached: 2"
    }
    frozen_clock.advance(days=31)
    assert scrape(app_client, key["key"], url).status_code == 200
    keys.revoke(conn, key["prefix"])
    frozen_clock.advance(days=-31)
    assert scrape(app_client, key["key"], url).json() == INVALID
    assert scrape(app_client, "test-key", url).status_code == 200
    usage = "SELECT count FROM key_usage WHERE month = '2026-01'"
    assert conn.execute(usage).fetchall() == [(2,)]


def test_429_at_the_limit_and_no_slot_leaks(app_client, conn, target):
    key = keys.create(conn, "a", concurrency=1)["key"]
    url = f"{target.url}/hold"
    for bad_url, params in ((url, {"screenshot": "true"}), (url, {"extract_rules": "{"}), ("", {})):
        assert scrape(app_client, key, bad_url, **params).status_code == 400
    for path, params in [
        ("/binary", {"extract_rules": '{"t": "h1"}'}),
        ("/status/404", {}),
        ("/slow?s=2", {"timeout": "1000"}),
    ]:
        assert scrape(app_client, key, f"{target.url}{path}", **params).status_code != 429
    assert scrape(app_client, key, "http://127.0.0.1:1/").status_code == 500
    first = threading.Thread(target=scrape, args=(app_client, key, url))
    first.start()
    while not any(r["path"] == "/hold" for r in target.requests):
        time.sleep(0.01)
    assert scrape(app_client, key, url).json() == {"message": "Too many concurrent requests"}
    target.hold.set()
    first.join()
    assert scrape(app_client, key, url).status_code == 200


@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
async def test_an_exception_or_a_cancel_releases_the_slot(conn, database, monkeypatch, failure):
    app = app_module.create_app()
    app.state.db = database
    key = keys.create(conn, "a", concurrency=1)

    async def fail(p, headers):
        raise failure

    monkeypatch.setattr(app_module, "run_scrape", fail)
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # The sandbox middleware turns a cancel into an other error.
        with pytest.raises(BaseException):  # noqa: B017, PT011 (any error type)
            await client.get("/api/v1/", params={"api_key": key["key"], "url": "http://a.test/"})
    assert app.state.in_flight[key["id"]] == 0


@pytest.mark.parametrize(
    ("path", "params", "status", "added"),
    [
        ("/html", {}, 200, 1),
        ("/status/404", {}, 404, 1),
        ("/binary", {"extract_rules": '{"t": "h1"}'}, 400, 1),
        ("/slow?s=2", {"timeout": "1000"}, 500, 0),
        ("/html", {"screenshot": "true"}, 400, 0),
        ("/private", {}, 400, 0),
        ("closed", {}, 500, 0),
    ],
)
def test_usage_counts_only_a_target_answer(
    app_client, conn, target, monkeypatch, path, params, status, added
):
    if path == "/private":
        monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
        settings.cache_clear()
    url = "http://127.0.0.1:1/" if path == "closed" else f"{target.url}{path}"
    response = scrape(app_client, keys.create(conn, "a")["key"], url, **params)
    assert response.status_code == status
    assert conn.execute("SELECT COALESCE(SUM(count), 0) FROM key_usage").fetchone()[0] == added


def test_a_failed_usage_write_keeps_the_target_answer(
    app_client, conn, target, monkeypatch, caplog
):
    async def locked(database, key_id):
        raise sqlite3.OperationalError("locked by http://u:p@example.com/?api_key=x\nsecond line")

    monkeypatch.setattr(db, "add_usage", locked)
    key = keys.create(conn, "a")["key"]
    assert scrape(app_client, key, f"{target.url}/html").status_code == 200
    # One redacted line with no traceback. The test client logs the request URL itself.
    [record] = [r for r in caplog.records if r.name == "pyscrap" and r.levelname == "ERROR"]
    message = record.getMessage()
    assert message.startswith("usage write failed key_id=1: locked by http://")
    assert record.exc_info is None
    for secret in (key, "u:p", "api_key=x", "second line"):
        assert secret not in message
