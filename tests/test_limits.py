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
