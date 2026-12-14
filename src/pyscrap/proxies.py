"""The proxy pool. The proxies table holds each URL encrypted with Fernet (PLAN 4.6).

Only `display` (the URL with the password as ***) leaves this module. The decrypted
URL goes only into the fetch.Proxy that the transports get.
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from cryptography.fernet import Fernet, InvalidToken

from . import clock, keyfile
from .db import Database

MAX_URL = 2048
# fetch.Proxy.hide replaces each copy of the password text, so a short password breaks logs.
MIN_PASSWORD = 8
UNREADABLE = "Cannot decrypt this proxy. Add it again."


class ProxyURLError(ValueError):
    """The proxy URL is not valid. The admin API answers 400 with this message."""


@dataclass(frozen=True)
class ProxyRow:
    id: int
    label: str
    display: str
    country: str | None
    premium: bool
    enabled: bool
    last_check_at: str | None
    last_check_ok: bool | None
    last_check_error: str | None
    last_exit_ip: str | None
    created_at: str
    error: str | None = None  # UNREADABLE when the secret key cannot decrypt the URL.


def _fernet(data_dir: Path) -> Fernet:
    return Fernet(keyfile.fernet_key(keyfile.load_secret_key(data_dir)))


def _decrypt(fernet: Fernet, token: bytes) -> str | None:
    try:
        return fernet.decrypt(token).decode()
    except InvalidToken:
        return None


def validate(url: str) -> str:
    """Return the URL, or raise ProxyURLError."""
    if len(url) > MAX_URL:
        raise ProxyURLError(f"The proxy URL must have at most {MAX_URL:,} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in url):
        raise ProxyURLError("The proxy URL must not have control characters")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ProxyURLError("The proxy URL must start with http:// or https://")
    try:
        parts.port  # noqa: B018 (raises on a bad port)
    except ValueError as exc:
        raise ProxyURLError("The proxy URL has a port that is not valid") from exc
    if not parts.hostname:
        raise ProxyURLError("The proxy URL has no host")
    if parts.password is not None and len(unquote(parts.password)) < MIN_PASSWORD:
        raise ProxyURLError(f"The proxy password must have at least {MIN_PASSWORD} characters")
    return url


def display(url: str) -> str:
    """The URL with the password replaced by ***."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    userinfo, _, hostport = parts.netloc.rpartition("@")
    netloc = f"{userinfo.partition(':')[0]}:***@{hostport}"
    return parts._replace(netloc=netloc).geturl()


def _country(country: str | None) -> str | None:
    return country.strip().lower() or None if country else None


async def add(
    database: Database, label: str, url: str, country: str | None = None, premium: bool = False
) -> int:
    """Store a new proxy. Return its id. A bad URL raises ProxyURLError."""
    # database.path is $DATA/pyscrap.db, so its folder holds .secrets.
    token = _fernet(database.path.parent).encrypt(validate(url).encode())
    return await database.write(
        lambda conn: (
            conn.execute(
                "INSERT INTO proxies (label, url_encrypted, display, country, premium, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    label,
                    token,
                    display(url),
                    _country(country),
                    int(premium),
                    clock.iso(clock.now()),
                ),
            ).lastrowid
        )
    )


async def list_proxies(database: Database) -> list[ProxyRow]:
    """All proxies by id. A row that the secret key cannot decrypt has `error` set."""
    fernet = _fernet(database.path.parent)
    rows = await database.read(_select_all)
    return [
        ProxyRow(**row, error=None if _decrypt(fernet, token) else UNREADABLE)
        for token, row in rows
    ]


def _select_all(conn: sqlite3.Connection) -> list[tuple[bytes, dict]]:
    cursor = conn.execute(
        "SELECT url_encrypted, id, label, display, country, premium, enabled, last_check_at,"
        " last_check_ok, last_check_error, last_exit_ip, created_at FROM proxies ORDER BY id"
    )
    names = [column[0] for column in cursor.description][1:]
    out = []
    for token, *values in cursor:
        row = dict(zip(names, values, strict=True))
        row["premium"], row["enabled"] = bool(row["premium"]), bool(row["enabled"])
        if row["last_check_ok"] is not None:
            row["last_check_ok"] = bool(row["last_check_ok"])
        out.append((token, row))
    return out
