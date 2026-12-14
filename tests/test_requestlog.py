import pytest
from fastapi.testclient import TestClient

from pyscrap import db, keys, requestlog
from pyscrap.app import create_app
from pyscrap.config import settings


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


async def logged(database, columns="host, status"):
    return await database.read(
        lambda conn: conn.execute(f"SELECT {columns} FROM request_log ORDER BY id").fetchall()
    )


async def test_a_bad_batch_does_not_stop_the_writer(writer, caplog):
    requestlog.put(row(status=None))
    await requestlog.drain()
    requestlog.put(row())
    await requestlog.drain()
    assert await logged(writer) == [("example.com", 200)]
    assert "lost a batch of 1 rows" in caplog.text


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
