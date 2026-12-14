"""SQLite access. One thread does all writes. Each reader thread has its own connection."""

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def connect(path: Path) -> sqlite3.Connection:
    """Open a connection with no implicit transactions and the pragmas of every connection."""
    conn = sqlite3.connect(path, autocommit=True, check_same_thread=False)
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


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
        conn = self._write_conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = fn(conn)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        return result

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
