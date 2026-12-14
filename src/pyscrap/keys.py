"""API keys in the database: create, list, revoke, and the lookup of each request.

The database stores the sha256 of a key and its first 8 chars, never the key.
"""

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass

from . import clock

# The hash is not in this list, so no caller can show it.
COLUMNS = "id, name, prefix, monthly_quota, max_concurrency, created_at, revoked_at, last_used_at"


@dataclass(frozen=True)
class Key:
    id: int
    name: str
    monthly_quota: int | None
    max_concurrency: int | None
    used: int  # the usage of the current UTC month


def _sha256(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict]:
    cursor = conn.execute(sql, args)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor]


def create(
    conn: sqlite3.Connection, name: str, quota: int | None = None, concurrency: int | None = None
) -> dict:
    """Store a new key. Only this result holds the full key."""
    key = "psk_" + secrets.token_urlsafe(24)
    key_id = conn.execute(
        "INSERT INTO api_keys (name, prefix, hash, monthly_quota, max_concurrency, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (name, key[:8], _sha256(key), quota, concurrency, clock.iso(clock.now())),
    ).lastrowid
    return {**_rows(conn, f"SELECT {COLUMNS} FROM api_keys WHERE id = ?", (key_id,))[0], "key": key}


def list_keys(conn: sqlite3.Connection) -> list[dict]:
    return _rows(conn, f"SELECT {COLUMNS} FROM api_keys ORDER BY id")


def revoke(conn: sqlite3.Connection, ref: str) -> dict | None:
    """Revoke the one key with this id or prefix. Return the key as it was before.

    Return None when no key or more than one key matches.
    """
    found = _rows(
        conn, f"SELECT {COLUMNS} FROM api_keys WHERE CAST(id AS TEXT) = ? OR prefix = ?", (ref, ref)
    )
    if len(found) != 1:
        return None
    if found[0]["revoked_at"] is None:
        conn.execute(
            "UPDATE api_keys SET revoked_at = ? WHERE id = ?",
            (clock.iso(clock.now()), found[0]["id"]),
        )
    return found[0]


def find(conn: sqlite3.Connection, key: str) -> Key | None:
    """Return the key if it exists and is not revoked. Each request reads the database."""
    row = conn.execute(
        "SELECT k.id, k.name, k.monthly_quota, k.max_concurrency, COALESCE(u.count, 0)"
        " FROM api_keys k LEFT JOIN key_usage u ON u.key_id = k.id AND u.month = ?"
        " WHERE k.hash = ? AND k.revoked_at IS NULL",
        (clock.now().strftime("%Y-%m"), _sha256(key)),
    ).fetchone()
    return Key(*row) if row else None
