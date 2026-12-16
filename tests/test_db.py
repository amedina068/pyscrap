import asyncio
import sqlite3
import threading
import time

import pytest

from pyscrap import db


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "pyscrap.db")
    yield database
    database.close()


def pragma(name):
    return lambda conn: conn.execute(f"PRAGMA {name}").fetchone()[0]


async def test_read_connection_sets_the_pragmas(database):
    assert await database.read(pragma("foreign_keys")) == 1
    assert await database.read(pragma("journal_mode")) == "wal"
    assert await database.read(pragma("synchronous")) == 1  # NORMAL
    assert await database.read(pragma("busy_timeout")) == 5000


async def test_write_runs_in_an_immediate_transaction_on_one_thread(database):
    def probe(conn):
        return conn.in_transaction, threading.get_ident()

    first, second = await database.write(probe), await database.write(probe)
    assert first[0] is True
    assert first[1] == second[1] != threading.get_ident()
    assert await database.write(pragma("foreign_keys")) == 1


async def test_failed_write_rolls_back(database):
    await database.write(lambda conn: conn.execute("CREATE TABLE t (x INTEGER)"))

    def insert_then_fail(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        raise ValueError("stop")

    with pytest.raises(ValueError, match=r"^stop$"):
        await database.write(insert_then_fail)
    count = await database.read(lambda conn: conn.execute("SELECT count(*) FROM t").fetchone()[0])
    assert count == 0


async def test_failed_commit_does_not_block_the_next_write(database):
    schema = (
        "CREATE TABLE p (id INTEGER PRIMARY KEY);"
        "CREATE TABLE c (p INTEGER REFERENCES p (id) DEFERRABLE INITIALLY DEFERRED);"
    )
    await database.write(lambda conn: conn.executescript(schema))
    # The deferred foreign key fails at COMMIT, not in the body.
    with pytest.raises(sqlite3.IntegrityError):
        await database.write(lambda conn: conn.execute("INSERT INTO c VALUES (1)"))
    await database.write(lambda conn: conn.execute("INSERT INTO p VALUES (1)"))
    count = await database.read(lambda conn: conn.execute("SELECT count(*) FROM p").fetchone()[0])
    assert count == 1


async def test_held_write_lock_does_not_stall_a_read(database):
    await database.write(lambda conn: conn.execute("CREATE TABLE t (x INTEGER)"))
    # A second writer (for example the CLI process) holds the strongest write lock.
    other = sqlite3.connect(database.path, autocommit=True)
    other.execute("BEGIN EXCLUSIVE")
    other.execute("INSERT INTO t VALUES (1)")
    started = time.monotonic()
    count = await database.read(lambda conn: conn.execute("SELECT count(*) FROM t").fetchone()[0])
    elapsed = time.monotonic() - started
    other.execute("ROLLBACK")
    other.close()
    assert count == 0
    assert elapsed < 0.1


async def test_close_stops_the_writer_and_closes_every_read_connection(tmp_path):
    database = db.Database(tmp_path / "pyscrap.db")

    def slow_read(conn):  # Each read holds its thread, so the reads use different threads.
        time.sleep(0.05)
        return conn

    conns = set(await asyncio.gather(*(database.read(slow_read) for _ in range(3))))
    assert len(conns) == 3
    database.close()
    with pytest.raises(RuntimeError):
        await database.write(pragma("foreign_keys"))
    for conn in conns:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")


@pytest.mark.parametrize(("code", "busy"), [(5, True), (261, True), (517, True), (6, False)])
def test_wal_switch_retries_every_busy_code(code, busy):
    # 261 is SQLITE_BUSY_RECOVERY and 517 is SQLITE_BUSY_SNAPSHOT. 6 is SQLITE_LOCKED.
    error = sqlite3.OperationalError("database is locked")
    error.sqlite_errorcode = code
    assert db._is_busy(error) is busy
