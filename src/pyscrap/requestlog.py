"""The request log. run_scrape puts one row on a bounded queue on every exit.

One writer task inserts the rows through the write executor, so a scrape never
waits for the database. When the queue is full, the row is dropped and counted.
"""

import asyncio
import logging
import sqlite3
from datetime import timedelta
from functools import partial
from urllib.parse import urlsplit

from . import clock
from .config import settings
from .db import Database
from .redact import redact

log = logging.getLogger("pyscrap")

QUEUE_SIZE = 10_000
BATCH_SIZE = 100
COLUMNS = (
    "created_at, key_id, key_label, host, url, render_js, transport, proxy_id, status, kind,"
    " duration_ms, bytes, error"
).split(", ")
# Stdlib SQLite has no DELETE ... LIMIT, so the purge deletes by id (PLAN 12.3).
PURGE_CHUNK = 5000
PURGE = (
    "DELETE FROM request_log WHERE id IN (SELECT id FROM request_log"
    f" WHERE created_at < ? ORDER BY created_at LIMIT {PURGE_CHUNK})"
)
INSERT = f"INSERT INTO request_log ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})"


class _Writer:
    def __init__(self, database: Database, size: int) -> None:
        self.database = database
        self.queue: asyncio.Queue[dict] = asyncio.Queue(size)
        self.dropped = 0
        self.tasks = [asyncio.create_task(self._write_loop()), asyncio.create_task(self._purge())]

    async def _purge(self) -> None:
        while True:
            try:
                await purge(self.database, settings().log_retention_days)
            except Exception:
                log.exception("the request log purge failed")
            await asyncio.sleep(3600)

    async def _write_loop(self) -> None:
        while True:
            # A batch takes the rows that wait, up to 100. The log stays one write behind.
            batch = [await self.queue.get()]
            while len(batch) < BATCH_SIZE and not self.queue.empty():
                batch.append(self.queue.get_nowait())
            try:
                await self.database.write(partial(_insert, batch=batch))
            except Exception:
                log.exception("the request log lost a batch of %d rows", len(batch))
            for _ in batch:
                self.queue.task_done()


def _insert(conn: sqlite3.Connection, batch: list[dict]) -> None:
    conn.executemany(INSERT, [[row[name] for name in COLUMNS] for row in batch])
    # The newest row of each key wins, so each key gets one update.
    used = {row["key_id"]: row["created_at"] for row in batch if row["key_id"] is not None}
    conn.executemany(
        "UPDATE api_keys SET last_used_at = ? WHERE id = ?", [(at, id_) for id_, at in used.items()]
    )


async def purge(database: Database, days: int) -> int:
    """Delete the rows older than `days`. Each chunk commits, so the writer waits little."""
    cutoff = clock.iso(clock.now() - timedelta(days=days))
    total = 0
    while True:
        deleted = await database.write(lambda conn: conn.execute(PURGE, (cutoff,)).rowcount)
        total += deleted
        if deleted < PURGE_CHUNK:
            return total


_writer: _Writer | None = None


def start(database: Database, size: int = QUEUE_SIZE) -> None:
    global _writer
    _writer = _Writer(database, size)


def put(row: dict) -> None:
    """Queue one row and never wait. With no writer, for example in a unit test, do nothing."""
    if _writer is None:
        return
    host = urlsplit(row["url"]).hostname or ""
    row = {**row, "url": redact(row["url"]), "error": redact(row["error"]), "host": host}
    try:
        _writer.queue.put_nowait({**row, "created_at": clock.iso(clock.now())})
    except asyncio.QueueFull:
        _writer.dropped += 1


def dropped() -> int:
    return _writer.dropped if _writer else 0


async def drain(timeout: float = 5) -> None:
    """Wait until the writer has handled each queued row."""
    if _writer is not None:
        await asyncio.wait_for(_writer.queue.join(), timeout)


async def stop(timeout: float = 5) -> None:
    """Drain the queue for up to `timeout` seconds, then stop the writer."""
    global _writer
    if _writer is None:
        return
    try:
        await drain(timeout)
    except TimeoutError:
        log.warning("the request log lost %d rows at shutdown", _writer.queue.qsize())
    for task in _writer.tasks:
        task.cancel()
    await asyncio.gather(*_writer.tasks, return_exceptions=True)
    _writer = None
