import asyncio
import logging
import time
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from pyscrap import db, owner
from pyscrap.admin import auth, routers
from pyscrap.app import create_app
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
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert "Max-Age=604800" in cookie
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


def test_only_3_routes_are_public_and_a_new_private_route_needs_a_session(monkeypatch):
    public = {("/admin/api/setup/status", "GET"), ("/admin/api/setup", "POST")}
    public.add(("/admin/api/login", "POST"))
    assert {(route.path, *route.methods) for route in routers.public.routes} == public
    monkeypatch.setattr(routers.private, "routes", list(routers.private.routes))
    routers.private.add_api_route("/dummy", lambda: {"ok": True})
    with TestClient(create_app()) as client:
        assert client.get("/admin/api/dummy").status_code == 401
        body = {"token": owner.new_token(settings().data_dir), "password": PASSWORD}
        assert client.post("/admin/api/setup", json=body, headers=ORIGIN).status_code == 204
        assert client.get("/admin/api/dummy").json() == {"ok": True}


def wait(answer) -> tuple[str, str]:
    return answer.json()["message"].split(". ", 1)[1], answer.headers["retry-after"]


def test_the_6th_try_after_5_failures_in_15_minutes_gets_429(frozen_clock, owned):
    for _ in range(5):
        assert login(owned, "wrong password").status_code == 401
    too_many = login(owned)
    assert too_many.status_code == 429
    assert too_many.json()["message"] == "Too many failed attempts. Try again in 15 minutes."
    assert too_many.headers["retry-after"] == "900"
    frozen_clock.advance(minutes=10, seconds=30)
    assert wait(login(owned)) == ("Try again in 5 minutes.", "270")
    frozen_clock.advance(minutes=4, seconds=1)
    assert wait(login(owned)) == ("Try again in 1 minute.", "29")
    frozen_clock.advance(seconds=29)
    assert login(owned).status_code == 204


def test_the_4th_wrong_password_warns_that_one_more_blocks_the_login(owned):
    messages = [login(owned, "wrong password").json()["message"] for _ in range(5)]
    warning = "Wrong password. One more wrong try blocks the login for 15 minutes."
    assert messages == ["Wrong password."] * 3 + [warning, "Wrong password."]


def make_key(client, origin: str):
    return client.post("/admin/api/keys", json={"name": "crawler"}, headers={"origin": origin})


BAD_ORIGINS = [
    "https://testserver",
    "http://testserver/",
    "HTTP://testserver",
    "http://testserver ",
]


@pytest.mark.parametrize("origin", BAD_ORIGINS)
def test_a_write_needs_the_exact_origin_of_the_instance(owned, origin):
    login(owned)
    assert make_key(owned, origin).status_code == 403
    assert make_key(owned, "http://testserver").status_code == 201


def test_the_scheme_is_not_compared_when_an_untrusted_proxy_sends_it(owned):
    login(owned)
    owned.headers["x-forwarded-proto"] = "https"
    assert make_key(owned, "https://testserver").status_code == 201


REBIND = {"host": "rebind.attacker.example:8080", "origin": "http://rebind.attacker.example:8080"}


def test_a_write_with_an_unknown_host_gets_421_and_no_failure_counts(owned):
    for _ in range(6):
        refused = owned.post("/admin/api/login", json={"password": "wrong"}, headers=REBIND)
        assert refused.status_code == 421
    assert owned.post("/admin/api/setup", json={}, headers=REBIND).status_code == 421
    assert owned.app.state.login_failures == {}
    assert login(owned).status_code == 204
    assert owned.post("/admin/api/logout", headers=REBIND).status_code == 421
    assert "PYSCRAP_ALLOWED_HOSTS" in refused.json()["message"]


@pytest.mark.parametrize(
    ("host", "allowed"),
    [
        ("127.0.0.1:8080", True),
        ("[::1]:8080", True),
        ("192.0.2.1", True),
        ("LocalHost:8080", True),
        ("Admin.Example.com:8443", True),
        ("other.example", True),
        ("rebind.attacker.example", False),
        ("admin.example.com.evil.example", False),
        ("user@127.0.0.1", False),
        ("127.0.0.1:bad", False),
        ("", False),
    ],
)
def test_ip_and_localhost_hosts_pass_and_a_name_must_be_listed(host, allowed):
    assert auth.host_allowed(host, " admin.example.com:443 ,OTHER.example") is allowed


def test_the_allowed_host_names_come_from_the_environment(owned, monkeypatch):
    monkeypatch.setenv("PYSCRAP_ALLOWED_HOSTS", "rebind.attacker.example")
    settings.cache_clear()
    assert owned.post("/admin/api/login", json={}, headers=REBIND).status_code == 401


def test_the_limiter_keeps_10000_clients():
    failures = {}
    for n in range(10_001):
        auth.add_failure(failures, str(n))
    assert len(failures) == 10_000
    assert "0" not in failures


def test_admin_answers_have_one_error_shape_and_no_store(app_client, caplog):
    caplog.set_level(logging.DEBUG)
    body = {"token": 1, "password": "secret password"}
    invalid = app_client.post("/admin/api/setup", json=body, headers=ORIGIN)
    assert invalid.json() == {"message": "Input should be a valid string", "field": "token"}
    assert invalid.status_code == 422
    assert "secret password" not in caplog.text + invalid.text
    assert invalid.headers["cache-control"] == "no-store"
    assert invalid.headers["referrer-policy"] == "no-referrer"
    assert app_client.get("/admin/api/nope").json() == {"message": "Not Found", "field": ""}
    assert app_client.get("/admin/api/login").json()["message"] == "Method Not Allowed"
    assert app_client.get("/setup").headers["cache-control"] == "no-store"


def count_scrypt(monkeypatch) -> list[int]:
    """Patch scrypt. Each call records how many calls run at that time."""
    verify, calls, running = owner.verify_password, [], []

    def counted(*args):
        running.append(1)
        calls.append(len(running))
        time.sleep(0.05)
        running.pop()
        return verify(*args)

    monkeypatch.setattr(owner, "verify_password", counted)
    return calls


async def ten_wrong_logins(app) -> list[int]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        tries = [login(client, "wrong password") for _ in range(10)]
        return sorted(answer.status_code for answer in await asyncio.gather(*tries))


async def test_10_concurrent_wrong_logins_run_scrypt_5_times_2_at_once(owned, monkeypatch):
    calls = count_scrypt(monkeypatch)
    codes = await ten_wrong_logins(owned.app)
    assert (codes, len(calls), max(calls)) == ([401] * 5 + [429] * 5, 5, 2)


def test_two_apps_on_two_event_loops_each_limit_scrypt(owned, monkeypatch):
    calls = count_scrypt(monkeypatch)
    with TestClient(create_app()) as second:
        rounds = [asyncio.run(ten_wrong_logins(app)) for app in (owned.app, second.app)]
    assert rounds == [[401] * 5 + [429] * 5] * 2
    assert (len(calls), max(calls)) == (10, 2)


async def login_from(app, ip: str, password: str = "wrong password") -> int:
    transport = httpx.ASGITransport(app=app, client=(ip, 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return (await login(client, password)).status_code


@pytest.mark.parametrize(
    ("five", "same", "other"),
    [
        ([f"2001:db8::{n}" for n in range(1, 6)], "2001:db8::ffff:6", "2001:db8:0:1::1"),
        (["::ffff:192.0.2.6"] * 5, "192.0.2.6", "192.0.2.7"),
    ],
)
async def test_the_limiter_groups_ipv6_by_64_and_mapped_ipv4_as_ipv4(owned, five, same, other):
    assert [await login_from(owned.app, ip) for ip in five] == [401] * 5
    assert await login_from(owned.app, same, PASSWORD) == 429
    assert await login_from(owned.app, other, PASSWORD) == 204


def test_a_login_or_setup_that_overlaps_owner_reset_gets_an_ended_session(app_client, monkeypatch):
    def wipe(*_):
        with closing(db.connect(settings().db_path)) as conn:
            owner.reset(conn)

    body = {"token": owner.new_token(settings().data_dir), "password": PASSWORD}
    assert app_client.post("/admin/api/setup", json=body, headers=ORIGIN).status_code == 204
    verify = owner.verify_password
    monkeypatch.setattr(owner, "verify_password", lambda *args: wipe() or verify(*args))
    assert login(app_client).status_code == 204
    assert logout(app_client).status_code == 401
    monkeypatch.setattr(owner, "remove_token", wipe)
    body["token"] = owner.new_token(settings().data_dir)
    assert app_client.post("/admin/api/setup", json=body, headers=ORIGIN).status_code == 204
    assert logout(app_client).status_code == 401


def test_the_session_probe_answers_204_with_a_session_and_401_without(owned):
    assert owned.get("/admin/api/session").json() == {"message": "Log in first.", "field": ""}
    login(owned)
    assert owned.get("/admin/api/session").status_code == 204


def test_a_login_password_with_a_lone_surrogate_is_wrong_and_counts(owned):
    body = (
        '{"password": "eleven char\\ud800"}'  # No UTF-8 form, so httpx cannot send it with json=.
    )
    headers = ORIGIN | {"content-type": "application/json"}
    answers = [owned.post("/admin/api/login", content=body, headers=headers) for _ in range(4)]
    assert [answer.status_code for answer in answers] == [401] * 4
    assert answers[0].json() == {"message": "Wrong password.", "field": "password"}
    assert answers[3].json()["message"] == auth.LAST_TRY
