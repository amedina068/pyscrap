import asyncio

import pytest
from fastapi.testclient import TestClient

from pyscrap import cloudflare, db, fetch, keys, requestlog, scrape
from pyscrap.app import create_app
from pyscrap.config import settings
from pyscrap.params import parse_scrape_params
from pyscrap.scrape import run_scrape


def row(**changes) -> dict:
    base = {
        "key_id": None,
        "key_label": "env:1",
        "url": "https://example.com/a",
        "render_js": 0,
        "transport": "http",
        "proxy_id": None,
        "status": 200,
        "kind": "ok",
        "duration_ms": 5,
        "bytes": 10,
        "error": None,
    }
    return base | changes


@pytest.fixture
async def writer(database):
    requestlog.start(database)
    yield database
    await requestlog.stop()


async def until(check) -> None:
    # The checks read plain state that sets no event, so poll it.
    while not check():  # noqa: ASYNC110
        await asyncio.sleep(0.01)


async def logged(database, columns="host, status"):
    return await database.read(
        lambda conn: conn.execute(f"SELECT {columns} FROM request_log ORDER BY id").fetchall()
    )


async def test_a_bad_row_loses_only_itself(writer, caplog):
    for status in (200, None, 201):
        requestlog.put(row(status=status))
    await requestlog.drain()
    assert await logged(writer) == [("example.com", 200), ("example.com", 201)]
    assert requestlog.dropped() == 1
    assert "the request log lost one row" in caplog.text


async def test_rows_coalesce_for_up_to_1_s(writer, monkeypatch):
    sizes, insert = [], requestlog._insert
    monkeypatch.setattr(
        requestlog, "_insert", lambda c, batch: sizes.append(len(batch)) or insert(c, batch)
    )
    for _ in range(5):  # 0.2 s of rows in a 1 s window
        requestlog.put(row())
        await asyncio.sleep(0.05)
    await asyncio.wait_for(until(lambda: sizes), 5)
    assert sizes == [5]


async def test_the_flush_sets_last_used_at_once_for_each_key(writer, frozen_clock):
    conn = db.connect(writer.path)
    key = keys.create(conn, "a")
    frozen_clock.advance(minutes=5)
    for _ in range(3):
        requestlog.put(row(key_id=key["id"], key_label="a"))
    await requestlog.drain()
    used = conn.execute("SELECT last_used_at FROM api_keys").fetchone()[0]
    conn.close()
    assert used == "2026-01-15T12:05:00Z"
    assert len(await logged(writer)) == 3


async def test_a_full_queue_drops_and_counts(writer):
    await requestlog.stop()
    requestlog.start(writer, size=2)
    for _ in range(3):
        requestlog.put(row())
    assert requestlog.dropped() == 1
    await requestlog.drain()
    assert len(await logged(writer)) == 2


def test_the_lifespan_drains_the_queue_before_the_database_closes():
    with TestClient(create_app()) as client:
        for _ in range(50):
            client.portal.call(requestlog.put, row())
    conn = db.connect(settings().data_dir / "pyscrap.db")
    assert conn.execute("SELECT COUNT(*) FROM request_log").fetchone()[0] == 50
    conn.close()


def test_rows_follow_the_outcome_table(app_client, database, target, monkeypatch):
    conn = db.connect(database.path)
    key = keys.create(conn, "crawler")

    def get(api_key, url, **extra):
        params = {"api_key": api_key, "url": url, "render_js": "false", **extra}
        app_client.get("/api/v1/", params=params)

    get("wrong", f"{target.url}/html")  # 401: no row
    get("test-key", "")  # 400 before run_scrape: no row
    get("test-key", f"{target.url}/status/404")
    get(key["key"], f"{target.url}/html")
    get("test-key", "http://127.0.0.1:1/")
    get("test-key", f"{target.url}/slow?s=2", timeout="1000")
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "false")
    settings.cache_clear()
    get("test-key", f"{target.url}/html")  # 400 inside run_scrape

    async def challenge(*args, **kwargs):
        raise fetch.FetchError("no clearance", fetch.CHALLENGE)

    monkeypatch.setattr(cloudflare, "fetch_plain", challenge)
    get("test-key", "https://example.com/")
    app_client.portal.call(requestlog.drain)
    columns = "key_id, key_label, status, kind, transport, bytes > 0"
    rows = conn.execute(f"SELECT {columns} FROM request_log ORDER BY id").fetchall()
    conn.close()
    assert rows == [
        (None, "env:1", 404, "target_error", "http", True),
        (key["id"], "crawler", 200, "ok", "http", True),
        (None, "env:1", 500, "target_error", "http", False),
        (None, "env:1", 500, "timeout", "http", False),
        (None, "env:1", 400, "blocked", "http", False),
        (None, "env:1", 500, "challenge", "http", False),
    ]


async def test_a_cancelled_scrape_writes_one_row(writer, target):
    p = parse_scrape_params({"url": f"{target.url}/hold", "render_js": "false"})
    task = asyncio.create_task(run_scrape(p, {}, "env:1", database=None))
    await until(lambda: target.requests)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    target.hold.set()
    await requestlog.drain()
    assert await logged(writer, "status, error") == [(499, "The request was cancelled")]


async def test_the_row_hides_secrets(writer):
    url = "https://example.com/?api_key=SENTINEL"
    requestlog.put(row(url=url, error=f"at https://u:p@example.com/ and {url}"))
    await requestlog.drain()
    hidden = "https://example.com/?api_key=***"
    error = f"at https://***@example.com/ and {hidden}"
    assert await logged(writer, "url, error") == [(hidden, error)]


async def test_an_error_that_escapes_logs_500_not_499(writer, target, monkeypatch, caplog):
    def broken(*args, **kwargs):  # not a RuleError
        raise ValueError("at https://example.com/?token=SENTINEL")

    monkeypatch.setattr(scrape, "extract", broken)
    params = {"url": f"{target.url}/html", "extract_rules": '{"t": "h1"}'}
    p = parse_scrape_params({**params, "render_js": "false"})
    outcome = await run_scrape(p, {}, "env:1", database=None)
    await requestlog.drain()
    assert outcome.response.status_code == 500
    assert await logged(writer, "status, kind") == [(500, "target_error")]
    assert "ValueError" in caplog.text
    assert "SENTINEL" not in caplog.text


def add_rows(conn, created_at, count):
    columns = (
        "created_at, key_label, host, url, render_js, transport, status, kind, duration_ms, bytes"
    )
    values = (
        created_at,
        "env:1",
        "example.com",
        "https://example.com/",
        0,
        "http",
        200,
        "ok",
        1,
        1,
    )
    conn.executemany(
        f"INSERT INTO request_log ({columns}) VALUES ({', '.join('?' * 10)})", [values] * count
    )


async def test_the_purge_deletes_old_rows_in_chunks_of_5000(database, frozen_clock, monkeypatch):
    conn = db.connect(database.path)
    add_rows(conn, "2025-12-01T00:00:00Z", 12_000)
    add_rows(conn, "2026-01-10T00:00:00Z", 10)
    commits, write, pauses, sleep = [], database.write, [], asyncio.sleep
    monkeypatch.setattr(database, "write", lambda fn: commits.append(1) or write(fn))
    monkeypatch.setattr(asyncio, "sleep", lambda s: pauses.append(s) or sleep(0))
    assert await requestlog.purge(database, days=14) == 12_000
    monkeypatch.setattr(asyncio, "sleep", sleep)
    assert conn.execute("SELECT COUNT(*) FROM request_log").fetchone()[0] == 10
    assert len(commits) == 3
    assert pauses == [0.05, 0.05]
    add_rows(conn, "2025-12-01T00:00:00Z", 1)
    requestlog.start(database)  # the hourly loop runs one purge at start
    count = "SELECT COUNT(*) FROM request_log"
    await asyncio.wait_for(until(lambda: conn.execute(count).fetchone()[0] == 10), 5)
    await requestlog.stop()
    conn.close()
