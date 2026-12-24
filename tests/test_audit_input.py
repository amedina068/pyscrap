"""Crafted input, the owner password hash, the monthly quota and the admin body limit."""

import asyncio
import base64
import hashlib
import os
import threading
import time
from functools import partial

import httpx
import pytest
from fastapi.testclient import TestClient

from pyscrap import app as app_module
from pyscrap import db, keys, owner
from pyscrap.app import create_app
from pyscrap.config import settings
from pyscrap.extract import RuleError, extract
from pyscrap.params import ParamError, parse_scrape_params

URL = "https://example.com/"
HTML = "<html><body><h1>Hi</h1></body></html>"
PASSWORD = "twelve chars"
ORIGIN = {"origin": "http://testserver"}


@pytest.mark.parametrize("value", ["²", "١٢٣٤", "9" * 5000, "9" * 400, " 1500", "+1500"])
def test_a_wait_or_timeout_that_is_not_ascii_digits_is_ignored(value):
    p = parse_scrape_params({"url": URL, "wait": value, "timeout": value})
    assert (p.wait_ms, p.timeout) == (0, None)


@pytest.mark.parametrize("rules", ["[" * 100_000, "1" * 5000, '{"t": ' * 100_000])
def test_extract_rules_that_json_cannot_read_are_a_param_error(rules):
    with pytest.raises(ParamError, match=r"^extract_rules is not valid JSON: "):
        parse_scrape_params({"url": URL, "extract_rules": rules})


@pytest.mark.parametrize(
    "rule",
    [
        {"selector": 5},
        {"selector": None},
        {"selector": ["h1"]},
        {"selector": "h1", "selector_type": 1},
        {"selector": "h1", "type": ["item"]},
    ],
)
def test_a_rule_field_that_is_not_a_string_is_a_rule_error(rule):
    with pytest.raises(RuleError, match=r"^rule 't' "):
        extract(HTML, {"t": rule})


def test_rules_nested_too_deep_are_a_rule_error():
    rules: dict = {"t": "h1"}
    for _ in range(2000):
        rules = {"t": {"selector": "body", "output": rules}}
    with pytest.raises(RuleError, match=r"^extract_rules is nested too deeply$"):
        extract(HTML, rules)


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"wait": "²", "timeout": "²"}, 200),
        ({"timeout": "9" * 400}, 200),
        ({"extract_rules": "[" * 20_000}, 400),
        ({"extract_rules": '{"t": {"selector": 5}}'}, 400),
        ({"extract_rules": '{"t": {"selector": "//p[re:test(., \'^(a+)+$\')]"}}'}, 400),
    ],
)
def test_the_route_never_answers_500_for_crafted_params(target, params, status):
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        query = {"api_key": "test-key", "url": f"{target.url}/html", "render_js": "false"}
        response = client.get("/api/v1/", params={**query, **params})
    assert response.status_code == status
    if status == 400:
        assert set(response.json()) == {"message"}


def old_hash(password: str) -> str:
    """A hash with the scrypt params of pyscrap 0.1.0."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


@pytest.mark.real_scrypt
def test_the_hash_uses_scrypt_n_2_17_and_an_old_hash_still_verifies():
    stored = owner.hash_password(PASSWORD)
    assert stored.split("$")[:4] == ["scrypt", "131072", "8", "1"]
    assert owner.verify_password(PASSWORD, stored)
    assert not owner.needs_rehash(stored)
    old = old_hash(PASSWORD)
    assert owner.verify_password(PASSWORD, old)
    assert owner.needs_rehash(old)
    assert not owner.verify_password("wrong password", old)


def owner_app(database, password_hash: str | None = None):
    app = create_app()
    app.state.db = database
    app.state.session_key = b"k" * 32
    if password_hash:
        conn = db.connect(database.path)
        owner.create(conn, password_hash)
        conn.close()
    return app


def client_of(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=ORIGIN)


@pytest.mark.real_scrypt
async def test_a_good_login_with_an_old_hash_stores_a_new_hash(database):
    old = old_hash(PASSWORD)
    app = owner_app(database, old)
    epoch = await database.read(owner.epoch)
    async with client_of(app) as client:
        wrong = await client.post("/admin/api/login", json={"password": "wrong password"})
        assert wrong.status_code == 401
        assert (await database.read(owner.credentials))[0] == old
        good = await client.post("/admin/api/login", json={"password": PASSWORD})
        assert good.status_code == 204
    stored, new_epoch = await database.read(owner.credentials)
    assert stored.split("$")[1] == "131072"
    assert owner.verify_password(PASSWORD, stored)
    assert new_epoch == epoch  # The rehash does not end the other sessions.


@pytest.mark.real_scrypt
def test_the_rehash_does_not_replace_a_newer_password(database):
    conn = db.connect(database.path)
    owner.create(conn, "scrypt$newer")
    owner.replace_hash(conn, old=old_hash(PASSWORD), new=owner.hash_password(PASSWORD))
    assert owner.credentials(conn)[0] == "scrypt$newer"
    conn.close()


async def test_setup_runs_scrypt_in_the_scrypt_slots(database, monkeypatch):
    monkeypatch.setattr(owner, "hash_password", lambda password: "scrypt$fast")
    app = owner_app(database)
    body = {"token": owner.new_token(settings().data_dir), "password": PASSWORD}
    async with client_of(app) as client:
        for _ in range(2):
            await app.state.scrypt_slots.acquire()
        task = asyncio.create_task(client.post("/admin/api/setup", json=body))
        await asyncio.sleep(0.3)
        assert not task.done()
        app.state.scrypt_slots.release()
        assert (await task).status_code == 204


def test_the_quota_holds_for_parallel_requests_and_a_failed_try_gives_it_back(app_client, target):
    conn = db.connect(settings().db_path)
    key = keys.create(conn, "a", quota=1)["key"]
    usage = "SELECT COALESCE(SUM(count), 0) FROM key_usage"

    def scrape(url: str) -> httpx.Response:
        params = {"api_key": key, "url": url, "render_js": "false"}
        return app_client.get("/api/v1/", params=params)

    assert scrape("http://127.0.0.1:1/").status_code == 500
    assert conn.execute(usage).fetchone()[0] == 0
    first = threading.Thread(target=scrape, args=(f"{target.url}/hold",))
    first.start()
    while not any(r["path"] == "/hold" for r in target.requests):
        time.sleep(0.01)
    second = scrape(f"{target.url}/html")
    target.hold.set()
    first.join()
    assert second.json() == {"message": "Monthly API calls limit reached: 1"}
    assert [r["path"] for r in target.requests] == ["/hold"]
    assert conn.execute(usage).fetchone()[0] == 1
    conn.close()


async def test_the_reservation_is_one_statement_that_stops_at_the_quota(database):
    conn = db.connect(database.path)
    key_id = keys.create(conn, "a", quota=1)["id"]
    conn.close()
    reserve = partial(app_module._reserve, key_id=key_id, month="2026-01", quota=1)
    results = await asyncio.gather(*(database.write(reserve) for _ in range(5)))
    assert sorted(results) == [False] * 4 + [True]


TOO_LARGE = {"message": "The request body is too large.", "field": ""}


def chunks(size: int):
    for _ in range(size // 1024):
        yield b" " * 1024


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize(
    ("path", "size", "status"),
    [
        ("/admin/api/login", 64 * 1024 + 1024, 413),
        ("/admin/api/setup", 64 * 1024 + 1024, 413),
        ("/admin/api/playground", 1024 * 1024, 422),
        ("/admin/api/playground", 4 * 1024 * 1024 + 1024, 413),
    ],
)
def test_an_admin_body_over_the_limit_gets_413(app_client, path, size, status, streamed):
    body = chunks(size) if streamed else b" " * size
    headers = {**ORIGIN, "content-type": "application/json"}
    response = app_client.post(path, content=body, headers=headers)
    assert response.status_code == status
    if status == 413:
        assert response.json() == TOO_LARGE
        assert response.headers["cache-control"] == "no-store"


def test_the_setup_token_has_a_max_length_and_a_long_password_never_runs_scrypt(
    app_client, monkeypatch
):
    setup = app_client.post("/admin/api/setup", json={"token": "x" * 129}, headers=ORIGIN)
    assert (setup.status_code, setup.json()["field"]) == (422, "token")
    body = {"token": owner.new_token(settings().data_dir), "password": PASSWORD}
    assert app_client.post("/admin/api/setup", json=body, headers=ORIGIN).status_code == 204
    monkeypatch.setattr(owner, "verify_password", None)  # A call raises TypeError.
    login = app_client.post("/admin/api/login", json={"password": "x" * 1025}, headers=ORIGIN)
    assert login.json() == {"message": "Wrong password.", "field": "password"}
