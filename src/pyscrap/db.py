"""SQLite access. One thread does all writes. Each reader thread has its own connection."""

import asyncio
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from . import clock

MIGRATIONS = resources.files("pyscrap") / "migrations"


class SchemaTooNewError(RuntimeError):
    pass


def _is_busy(error: sqlite3.OperationalError) -> bool:
    # The low byte is the primary code. SQLITE_BUSY_RECOVERY (261) is also a busy error.
    return error.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY


def connect(path: Path) -> sqlite3.Connection:
    """Open a connection with no implicit transactions and the pragmas of every connection."""
    conn = sqlite3.connect(path, autocommit=True, check_same_thread=False)
    conn.execute("PRAGMA busy_timeout = 5000")
    # SQLite does not use the busy timeout for the switch to WAL. Two processes that
    # open a new file at the same time can get SQLITE_BUSY, so retry for 5 s.
    deadline = time.monotonic() + 5
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            break
        except sqlite3.OperationalError as error:
            if not _is_busy(error) or time.monotonic() > deadline:
                raise
            time.sleep(0.01)
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def _immediate(conn: sqlite3.Connection) -> Iterator[None]:
    """One BEGIN IMMEDIATE transaction. Any error, also in COMMIT, rolls it back."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _user_version(conn: sqlite3.Connection) -> int:
    version: int = conn.execute("PRAGMA user_version").fetchone()[0]
    return version


def migrate(path: Path, folder: Traversable = MIGRATIONS) -> int:
    """Apply each NNN_*.sql file that is newer than user_version. Return the new version.

    Each file runs in its own BEGIN IMMEDIATE transaction. A failed file leaves the
    old version and no partial schema. A second process waits for the lock, reads
    user_version again, and skips the files that the first process applied.
    """
    files = sorted(
        (int(match[1]), file)
        for file in folder.iterdir()
        if (match := re.fullmatch(r"(\d+)_\w+\.sql", file.name))
    )
    latest = files[-1][0] if files else 0
    conn = connect(path)
    try:
        if (version := _user_version(conn)) > latest:
            raise SchemaTooNewError(
                f"The database has schema version {version}, but this pyscrap knows only "
                f"version {latest}. Install a newer pyscrap or restore a backup of {path}."
            )
        for number, file in files:
            if number <= version:
                continue
            with _immediate(conn):
                if _user_version(conn) < number:
                    conn.executescript(file.read_text())
                    conn.execute(f"PRAGMA user_version = {number}")
        return _user_version(conn)
    finally:
        conn.close()


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._write_conn = connect(path)
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pyscrap-db-write")
        self._local = threading.local()
        self._read_conns: list[sqlite3.Connection] = []
        self._lock = threading.Lock()

    async def write[T](self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Run fn(conn) in one BEGIN IMMEDIATE transaction on the write thread."""
        return await asyncio.wrap_future(self._writer.submit(self._transaction, fn))

    def _transaction[T](self, fn: Callable[[sqlite3.Connection], T]) -> T:
        with _immediate(self._write_conn):
            return fn(self._write_conn)

    async def read[T](self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Run fn(conn) off the event loop on the read connection of the worker thread."""
        return await asyncio.to_thread(lambda: fn(self._read_conn()))

    def _read_conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._local.conn = connect(self.path)
            with self._lock:
                self._read_conns.append(conn)
        return conn

    def close(self) -> None:
        """Wait for the queued writes, then close every connection."""
        self._writer.shutdown(wait=True)
        self._write_conn.close()
        with self._lock:
            for conn in self._read_conns:
                conn.close()
            self._read_conns.clear()


async def add_usage(database: Database, key_id: int) -> None:
    """Add 1 to the usage of the key in the current UTC month."""
    month = clock.month()
    await database.write(
        lambda conn: conn.execute(
            "INSERT INTO key_usage (key_id, month, count) VALUES (?, ?, 1)"
            " ON CONFLICT (key_id, month) DO UPDATE SET count = count + 1",
            (key_id, month),
        )
    )
