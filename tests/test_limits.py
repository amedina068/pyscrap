import pytest

from pyscrap import db, keys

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
