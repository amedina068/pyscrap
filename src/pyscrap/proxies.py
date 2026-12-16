"""The proxy pool. The proxies table holds each URL encrypted with Fernet.

Only `display` (the URL with the password as ***) leaves this module. The decrypted
URL goes only into the fetch.Proxy that the transports get.
"""

import sqlite3
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urlsplit

from cryptography.fernet import Fernet, InvalidToken

from . import clock, cloudflare, fetch, keyfile
from .db import Database

MAX_URL = 2048
# fetch.Proxy.hide replaces each copy of the password text, so a short password breaks logs.
MIN_PASSWORD = 8
UNREADABLE = "Cannot decrypt this proxy. Add it again."

# The round-robin turn of each (premium, country) pick.
_turns: dict[tuple[bool, str], int] = {}


class PoolError(Exception):
    """The pool cannot serve this scrape. run_scrape answers `status` with this message."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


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
    last_check_latency_ms: int | None
    created_at: str
    error: str | None = None  # UNREADABLE when the secret key cannot decrypt the URL.


@cache  # A scrape must not read the key file and run HKDF each time.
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
    if any(ord(char) < 32 or 127 <= ord(char) < 160 for char in url):
        raise ProxyURLError("The proxy URL must not have control characters")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ProxyURLError("The proxy URL is not valid") from exc
    if parts.scheme not in ("http", "https"):
        raise ProxyURLError("The proxy URL must start with http:// or https://")
    host = parts.hostname or ""
    if not host or not host.isascii() or " " in host:
        raise ProxyURLError("The proxy host must have only ASCII characters and no spaces")
    if port == 0:
        raise ProxyURLError("The proxy URL has a port that is not valid")
    # display keeps the rest of the URL, so a secret there must not be stored.
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ProxyURLError("The proxy URL must not have a path, a query, or a fragment")
    if parts.username is not None and parts.password is None:
        raise ProxyURLError("The proxy URL must have a password after the user name")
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
    database: Database, label: str, url: str, country: str | None = None, *, premium: bool = False
) -> int:
    """Store a new proxy. Return its id. A bad URL raises ProxyURLError."""
    # database.path is $DATA/pyscrap.db, so its folder holds .secrets.
    token = _fernet(database.path.parent).encrypt(validate(url).encode())
    values = (label, token, display(url), _country(country), premium, clock.iso(clock.now()))
    sql = (
        "INSERT INTO proxies (label, url_encrypted, display, country, premium, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)"
    )
    # A successful INSERT always sets lastrowid.
    return await database.write(lambda conn: cast("int", conn.execute(sql, values).lastrowid))


async def edit(
    database: Database,
    proxy_id: int,
    label: str,
    country: str | None,
    *,
    premium: bool,
    enabled: bool,
    url: str | None = None,
) -> bool:
    """Replace the fields of a proxy. url=None keeps the URL. Return False for an unknown id."""
    sets: dict[str, object] = {
        "label": label,
        "country": _country(country),
        "premium": premium,
        "enabled": enabled,
    }
    if url is not None:
        token = _fernet(database.path.parent).encrypt(validate(url).encode())
        sets |= {"url_encrypted": token, "display": display(url)}
    columns = ", ".join(f"{name} = ?" for name in sets)
    sql = f"UPDATE proxies SET {columns} WHERE id = ?"  # noqa: S608 (constant column names)
    found = await database.write(
        lambda conn: conn.execute(sql, (*sets.values(), proxy_id)).rowcount
    )
    # A clearance belongs to the old exit, so the changed proxy must solve the challenge again.
    cloudflare.drop_proxy(proxy_id)
    return found > 0


async def delete(database: Database, proxy_id: int) -> bool:
    """Delete a proxy. AUTOINCREMENT never gives its id to a new proxy."""
    sql = "DELETE FROM proxies WHERE id = ?"
    found = await database.write(lambda conn: conn.execute(sql, (proxy_id,)).rowcount)
    cloudflare.drop_proxy(proxy_id)
    return found > 0


async def list_proxies(database: Database) -> list[ProxyRow]:
    """All proxies by id. A row that the secret key cannot decrypt has `error` set."""
    fernet = _fernet(database.path.parent)
    rows = await database.read(_select_all)
    return [
        ProxyRow(**row, error=None if _decrypt(fernet, token) else UNREADABLE)
        for token, row in rows
    ]


def _select_all(conn: sqlite3.Connection) -> list[tuple[bytes, dict[str, Any]]]:
    cursor = conn.execute(
        "SELECT url_encrypted, id, label, display, country, premium, enabled, last_check_at,"
        " last_check_ok, last_check_error, last_exit_ip, last_check_latency_ms, created_at FROM proxies"
        " ORDER BY id"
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


async def url_of(database: Database, proxy_id: int) -> str | None:
    """The decrypted URL of one proxy, or None for an unknown id. The proxy test uses it.

    A URL that the secret key cannot decrypt raises PoolError.
    """
    sql = "SELECT url_encrypted FROM proxies WHERE id = ?"
    found = await database.read(lambda conn: conn.execute(sql, (proxy_id,)).fetchone())
    if found is None:
        return None
    if (url := _decrypt(_fernet(database.path.parent), found[0])) is None:
        raise PoolError(UNREADABLE, 409)
    return url


async def pick(database: Database, *, premium: bool, country: str) -> fetch.Proxy | None:
    """The next proxy for a scrape. None means direct: the pool has no enabled proxy.

    No match raises PoolError. A direct fetch there would show the IP of this host.
    """
    rows = await database.read(_enabled)
    if not rows:
        return None
    matches = [
        (proxy_id, token, label)
        for proxy_id, token, is_premium, where, label in rows
        if bool(is_premium) == premium and country in ("", where)
    ]
    if not matches:
        flag = str(premium).lower()
        raise PoolError(f"No proxy matches premium_proxy={flag} country_code={country}", 400)
    turn = _turns[premium, country] = _turns.get((premium, country), -1) + 1
    proxy_id, token, label = matches[turn % len(matches)]
    if (url := _decrypt(_fernet(database.path.parent), token)) is None:
        raise PoolError(UNREADABLE, 500)
    return fetch.Proxy(proxy_id, url, label)


def _enabled(conn: sqlite3.Connection) -> list[tuple[int, bytes, int, str | None, str]]:
    return conn.execute(
        "SELECT id, url_encrypted, premium, country, label FROM proxies WHERE enabled = 1 ORDER BY id"
    ).fetchall()
