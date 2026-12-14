import pytest

from pyscrap import db, owner
from pyscrap.config import settings

ORIGIN = {"origin": "http://testserver"}
PASSWORD = "twelve chars"


@pytest.fixture
def owned(app_client):
    """An app client after setup, with no session cookie."""
    body = {"token": owner.new_token(settings().data_dir), "password": PASSWORD}
    assert app_client.post("/admin/api/setup", json=body, headers=ORIGIN).status_code == 204
    app_client.cookies.clear()
    return app_client


def login(client, password: str = PASSWORD):
    return client.post("/admin/api/login", json={"password": password}, headers=ORIGIN)


def logout(client):
    return client.post("/admin/api/logout", headers=ORIGIN)


def test_login_sets_a_strict_http_only_cookie_for_7_days(owned):
    cookie = login(owned).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Max-Age=604800" in cookie
    assert "Secure" not in cookie
    assert logout(owned).status_code == 204


def test_a_cookie_ends_at_logout(owned):
    login(owned)
    old = dict(owned.cookies)
    assert logout(owned).status_code == 204
    owned.cookies.update(old)
    assert logout(owned).json() == {"message": "Log in first.", "field": ""}


def test_a_cookie_ends_at_day_8(frozen_clock, owned):
    login(owned)
    frozen_clock.advance(days=7, seconds=1)
    assert logout(owned).status_code == 401


def test_a_wrong_password_or_a_bad_stored_hash_fails(owned):
    assert login(owned, "wrong password").json()["message"] == "Wrong password."
    conn = db.connect(settings().db_path)
    conn.execute("UPDATE owner SET password_hash = 'scrypt$x'")
    conn.close()
    assert login(owned).status_code == 401
