"""The proxy pool: validation, encryption, pick, and clearance drop."""

import shutil
import sqlite3

import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient
from fixtures.forward_proxy import ForwardProxy

from pyscrap import cloudflare, db, fetch, keys, proxies, requestlog
from pyscrap.app import create_app
from pyscrap.config import Settings, settings
from pyscrap.params import parse_scrape_params
from pyscrap.scrape import run_scrape

PASSWORD = "proxy-pw-S3CRET"
USAGE = "SELECT COUNT(*) FROM key_usage"
URL = f"http://proxyuser:{PASSWORD}@127.0.0.1:3128"


async def test_the_password_is_not_in_the_database_and_display_masks_it(database):
    proxy_id = await proxies.add(database, "one", URL)
    [row] = await proxies.list_proxies(database)
    assert (row.id, row.display, row.error) == (
        proxy_id,
        "http://proxyuser:***@127.0.0.1:3128",
        None,
    )
    for path in settings().data_dir.glob("pyscrap.db*"):
        assert PASSWORD.encode() not in path.read_bytes()


@pytest.mark.parametrize(
    "url",
    [
        "socks5://user:password1@127.0.0.1:1080",
        "ftp://127.0.0.1:21",
        "http://user:short@127.0.0.1:3128",
        "http://127.0.0.1:3128/" + "a" * 2048,
        "http://127.0.0.1:3128/\nX-Injected: 1",
        "http://:3128",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:0",
        "http://APITOKEN@127.0.0.1:3128",
        "http://127.0.0.1:3128/?key=SECRET",
        "http://127.0.0.1:3128/path",
        "http://127.0.0.1:3128/#fragment",
        "http://[::1",
        "http://gate way:3128",
        "http://gaté.example.com:3128",
        "http://127.0.0.1:3128/\x85",
    ],
)
async def test_a_bad_proxy_url_is_refused(database, url):
    with pytest.raises(proxies.ProxyURLError):
        await proxies.add(database, "bad", url)
    assert await proxies.list_proxies(database) == []


async def test_lost_secrets_give_a_typed_error_and_no_crash(database):
    await proxies.add(database, "one", URL)
    shutil.rmtree(settings().data_dir / ".secrets")
    proxies._fernet.cache_clear()  # The secrets are lost at a restart.
    [row] = await proxies.list_proxies(database)
    assert row.error == "Cannot decrypt this proxy. Add it again."
    with pytest.raises(proxies.PoolError, match="Cannot decrypt this proxy"):
        await proxies.pick(database, premium=False, country="")


@pytest.fixture(autouse=True)
def fresh_pool_state(monkeypatch):
    monkeypatch.setattr(proxies, "_turns", {})
    proxies._fernet.cache_clear()


@pytest.fixture
def forward_proxy():
    server = ForwardProxy()
    yield server
    server.stop()


def logged(app_client, database, columns="status, kind, proxy_id"):
    app_client.portal.call(requestlog.drain)
    conn = db.connect(database.path)
    try:
        return conn.execute(f"SELECT {columns} FROM request_log ORDER BY id").fetchall()
    finally:
        conn.close()


async def test_an_empty_pool_goes_direct(database):
    assert await proxies.pick(database, premium=True, country="us") is None


def test_pick_takes_premium_and_country_only_by_keyword(database):
    with pytest.raises(TypeError, match="positional"):
        proxies.pick(database, True, "us")


async def test_pick_filters_by_class_and_country_and_takes_turns(database):
    first = await proxies.add(database, "a", URL, country="US")
    second = await proxies.add(database, "b", URL, country="us")
    premium = await proxies.add(database, "c", URL, country="de", premium=True)
    assert [(await proxies.pick(database, premium=False, country="us")).id for _ in range(3)] == [
        first,
        second,
        first,
    ]
    assert (await proxies.pick(database, premium=True, country="")).id == premium
    assert (await proxies.pick(database, premium=True, country="de")).url == URL
    with pytest.raises(
        proxies.PoolError, match=r"^No proxy matches premium_proxy=false country_code=de$"
    ):
        await proxies.pick(database, premium=False, country="de")


def test_no_match_reads_the_app_database_and_adds_no_usage(tmp_path, target):
    # The app database is not at the path of the global settings.
    config = Settings(data_dir=tmp_path / "other", allow_private=True, _env_file=None)
    with TestClient(create_app(config)) as client:
        database = client.app.state.db
        client.portal.call(proxies.add, database, "standard", URL)
        key = client.portal.call(database.write, lambda conn: keys.create(conn, "crawler"))
        params = {"api_key": key["key"], "url": f"{target.url}/html", "render_js": "0"}
        response = client.get(
            "/api/v1/", params={**params, "premium_proxy": "1", "country_code": "US"}
        )
        rows = logged(client, database)
        usage = client.portal.call(database.read, lambda conn: conn.execute(USAGE).fetchone())
    message = "No proxy matches premium_proxy=true country_code=us"
    assert (response.status_code, response.json()) == (400, {"message": message})
    assert (target.requests, rows, usage) == ([], [(400, "proxy_error", None)], (0,))


def test_a_database_error_in_the_pick_gives_500_and_no_fetch(app_client, target, monkeypatch):
    def broken(conn):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(proxies, "_enabled", broken)
    params = {"api_key": TEST_KEY, "url": f"{target.url}/html", "render_js": "0"}
    assert app_client.get("/api/v1/", params=params).status_code == 500
    assert target.requests == []


async def test_an_unexpected_error_hides_the_proxy_password(database, target, monkeypatch):
    proxy = fetch.Proxy(await proxies.add(database, "standard", URL), URL)
    cloudflare.mark_stealth_host("127.0.0.1", proxy)

    async def broken(*args, **kwargs):
        raise RuntimeError(f"cannot open {URL}")

    monkeypatch.setattr(cloudflare, "browse", broken)
    p = parse_scrape_params({"url": f"{target.url}/html"})
    outcome = await run_scrape(p, {}, "env:1", database=database)
    assert (outcome.response.status_code, outcome.transport) == (500, "camoufox")
    assert PASSWORD not in outcome.error
    assert PASSWORD.encode() not in outcome.response.body


def test_a_scrape_goes_through_the_picked_proxy(app_client, database, target, forward_proxy):
    proxy_id = app_client.portal.call(proxies.add, database, "standard", forward_proxy.url)
    # Only the fixture proxy can reach this host name.
    url = target.url.replace("127.0.0.1", "site.example.com") + "/html"
    response = app_client.get(
        "/api/v1/", params={"api_key": TEST_KEY, "url": url, "render_js": "0"}
    )
    assert (response.status_code, forward_proxy.hits) == (200, 1)
    assert logged(app_client, database) == [(200, "ok", proxy_id)]


async def test_a_challenge_through_a_proxy_marks_only_that_proxy(database, target, monkeypatch):
    proxy_id = await proxies.add(database, "standard", URL)
    seen = []

    async def page(url, headers, deadline, proxy=None, **options):
        seen.append(proxy.id)
        return fetch.Result(200, url, b"ok", "text/html", "ok")

    monkeypatch.setattr(fetch, "fetch_browser", page)
    monkeypatch.setattr(cloudflare, "browse", page)
    monkeypatch.setattr(cloudflare, "is_challenge", lambda result: True)
    p = parse_scrape_params({"url": f"{target.url}/html"})
    outcome = await run_scrape(p, {}, "env:1", database=database)
    assert (outcome.transport, seen) == ("camoufox", [proxy_id, proxy_id])
    assert cloudflare.is_stealth_host("127.0.0.1", fetch.Proxy(proxy_id, URL))
    assert not cloudflare.is_stealth_host("127.0.0.1")


@pytest.mark.parametrize("change", ["edit", "disable", "delete"])
async def test_a_change_drops_the_clearances_of_the_proxy(database, change):
    old = fetch.Proxy(await proxies.add(database, "a", URL), URL)
    cloudflare.mark_stealth_host("example.com", old)
    if change == "delete":
        assert await proxies.delete(database, old.id)
    else:
        assert await proxies.edit(
            database, old.id, "b", "", premium=False, enabled=change == "edit"
        )
    assert not cloudflare.is_stealth_host("example.com", old)
    assert await proxies.pick(database, premium=False, country="") == (
        old if change == "edit" else None
    )


async def test_a_new_proxy_does_not_reuse_the_id_of_a_deleted_one(database):
    old = await proxies.add(database, "a", URL)
    await proxies.delete(database, old)
    assert await proxies.add(database, "b", URL) == old + 1
