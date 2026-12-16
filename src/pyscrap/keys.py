"""API keys in the database: create, list, revoke, and the lookup of each request.

The database stores the sha256 of a key and its first 8 chars, never the key.
"""

import hashlib
import secrets
import sqlite3
import unicodedata
from dataclasses import dataclass
from typing import Any

from . import clock

MAX_INT = 2**63 - 1  # The SQLite INTEGER limit. A larger int gives OverflowError.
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


def rows(conn: sqlite3.Connection, sql: str, args: tuple[object, ...] = ()) -> list[dict[str, Any]]:
    cursor = conn.execute(sql, args)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor]


class KeyInputError(ValueError):
    """A bad name or limit. The text is for the user, and `field` names the input."""

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


BAD_NUMBER = "Use a whole number above 0, or leave it empty."
# Control, format (bidi and zero-width), line and paragraph separators, and surrogates.
HIDDEN = {"Cc", "Cf", "Zl", "Zp", "Cs"}


def hidden(char: str) -> bool:
    return unicodedata.category(char) in HIDDEN


def _check(name: str, limits: dict[str, int | None]) -> None:
    if not name:
        raise KeyInputError("Type a name.", "name")
    if len(name) > 100:
        raise KeyInputError("Use 100 characters or fewer.", "name")
    if any(hidden(char) for char in name):
        raise KeyInputError("Remove the control and invisible characters from the name.", "name")
    # The log uses these labels. NFKC and casefold also catch look-alike names.
    folded = unicodedata.normalize("NFKC", name).casefold()
    if folded == "playground" or folded.startswith("env:"):
        raise KeyInputError("The log uses this name. Use another name.", "name")
    for field, value in limits.items():
        if value is not None and not 1 <= value <= MAX_INT:
            raise KeyInputError(BAD_NUMBER, field)


def create(
    conn: sqlite3.Connection, name: str, quota: int | None = None, concurrency: int | None = None
) -> dict[str, Any]:
    """Check the input, then store a new key. Only this result holds the full key."""
    name = name.strip()
    _check(name, {"monthly_quota": quota, "max_concurrency": concurrency})
    key = "psk_" + secrets.token_urlsafe(24)
    key_id = conn.execute(
        "INSERT INTO api_keys (name, prefix, hash, monthly_quota, max_concurrency, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (name, key[:8], _sha256(key), quota, concurrency, clock.iso(clock.now())),
    ).lastrowid
    sql = f"SELECT {COLUMNS} FROM api_keys WHERE id = ?"  # noqa: S608 (COLUMNS is a constant)
    return {**rows(conn, sql, (key_id,))[0], "key": key}


def list_keys(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return rows(conn, f"SELECT {COLUMNS} FROM api_keys ORDER BY id")  # noqa: S608 (a constant)


class UnknownKey(LookupError):
    pass


class AmbiguousKey(LookupError):
    pass


def revoke(conn: sqlite3.Connection, ref: str) -> dict[str, Any]:
    """Revoke the one key with this id or prefix. Return the key as it was before.

    A ref of digits only is an id. Run this in one BEGIN IMMEDIATE transaction, for example
    in Database.write, so that the read and the update see the same row.
    Raise UnknownKey when no key matches, and AmbiguousKey when two keys share the prefix.
    """
    column = "id" if ref.isascii() and ref.isdigit() else "prefix"
    sql = f"SELECT {COLUMNS} FROM api_keys WHERE {column} = ?"  # noqa: S608 (both are constants)
    found = rows(conn, sql, (ref,))
    if not found:
        raise UnknownKey(ref)
    if len(found) > 1:
        raise AmbiguousKey(ref)
    if found[0]["revoked_at"] is None:
        conn.execute(
            "UPDATE api_keys SET revoked_at = ? WHERE id = ?",
            (clock.iso(clock.now()), found[0]["id"]),
        )
    return found[0]


def find(conn: sqlite3.Connection, key: str) -> Key | None:
    """Return the key if it exists and is not revoked. Each request reads the database."""
    found = rows(
        conn,
        "SELECT k.id, k.name, k.monthly_quota, k.max_concurrency, COALESCE(u.count, 0) AS used"
        " FROM api_keys k LEFT JOIN key_usage u ON u.key_id = k.id AND u.month = ?"
        " WHERE k.hash = ? AND k.revoked_at IS NULL",
        (clock.month(), _sha256(key)),
    )
    return Key(**found[0]) if found else None
