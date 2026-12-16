"""The owner of this instance: the setup token and the password hash.

While no owner exists, a setup token in $DATA/.secrets/setup_token lets one person
set the password. The file is the only copy, so a token from a second process works.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from . import clock, keys
from .config import Settings

TOKEN_LIFE = timedelta(hours=1)
CREDENTIALS = "SELECT (SELECT password_hash FROM owner), (SELECT value FROM settings WHERE name = 'session_epoch')"  # One statement, so one snapshot.
MIN_PASSWORD = 12
MAX_PASSWORD = 1024
PASSWORD_LENGTH = f"Use a password of {MIN_PASSWORD} to {MAX_PASSWORD} characters."
BLANK_PASSWORD = "Use a password that has characters other than spaces."  # noqa: S105 - a message
SURROGATE_PASSWORD = "Remove the invisible characters from the password."  # noqa: S105 - a message
NEW_LINK = (
    " Run pyscrap setup-url on the server."
    " With Docker, the command is docker exec pyscrap pyscrap setup-url."
)
INVALID_LINK = (
    "This setup link is not valid. A newer setup URL replaced it, the link was used,"
    " or the link expired after 1 hour." + NEW_LINK
)
MISSING_LINK = "This instance has no owner. To set the password, open a setup link." + NEW_LINK


def token_path(data_dir: Path) -> Path:
    return data_dir / ".secrets" / "setup_token"


def new_token(data_dir: Path) -> str:
    """Write a new token with a 1-hour life (mode 600). It replaces the old token."""
    path = token_path(data_dir)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    body = json.dumps({"token": token, "expires_at": clock.iso(clock.now() + TOKEN_LIFE)})
    tmp = path.with_name(f".setup_token.{os.getpid()}")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as file:
        file.write(body)
    tmp.replace(path)
    return token


def token_ok(data_dir: Path, given: str) -> bool:
    """Read the token file now and compare in constant time. A bad or expired file fails."""
    try:
        stored = json.loads(token_path(data_dir).read_text())
        expires_at, token = datetime.fromisoformat(stored["expires_at"]), stored["token"].encode()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
    return clock.now() < expires_at and hmac.compare_digest(given.encode(), token)


def token_problem(data_dir: Path, given: str) -> str | None:
    """Return the message for a missing or bad token, or None for a good token."""
    if not given:
        return MISSING_LINK
    return None if token_ok(data_dir, given) else INVALID_LINK


def password_problem(password: str) -> str | None:
    """Return the message for a password that setup must refuse, or None."""
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return PASSWORD_LENGTH
    if any(unicodedata.category(char) == "Cs" for char in password):
        return SURROGATE_PASSWORD  # A lone surrogate has no UTF-8 form, so scrypt cannot hash it.
    if all(char.isspace() or keys.hidden(char) for char in password):
        return BLANK_PASSWORD  # Only white space, or characters that nobody can see.
    return None


def remove_token(data_dir: Path) -> None:
    token_path(data_dir).unlink(missing_ok=True)


def setup_url(config: Settings, token: str) -> str:
    host = "localhost" if config.host == "0.0.0.0" else config.host  # noqa: S104 - no bind here
    return f"http://{host}:{config.port}/setup?token={token}"


def setup_line(url: str) -> str:
    return f"→ Open {url} (valid for 1 hour, until you set a password)"


def exists(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM owner").fetchone() is not None


def create(conn: sqlite3.Connection, password_hash: str) -> int | None:
    """Add the owner in the caller's transaction. Return the epoch, or None when an owner exists."""
    if exists(conn):
        return None
    conn.execute(
        "INSERT INTO owner (id, password_hash, created_at) VALUES (1, ?, ?)",
        (password_hash, clock.iso(clock.now())),
    )
    return epoch(conn)


def credentials(conn: sqlite3.Connection) -> tuple[str | None, int]:
    row = conn.execute(CREDENTIALS).fetchone()
    return row[0], int(row[1] or 0)


def epoch(conn: sqlite3.Connection) -> int:
    return credentials(conn)[1]


def end_sessions(conn: sqlite3.Connection) -> None:
    """Add 1 to the session epoch. A cookie with an old epoch stops working."""
    conn.execute(
        "INSERT INTO settings (name, value) VALUES ('session_epoch', '1')"
        " ON CONFLICT (name) DO UPDATE SET value = CAST(value AS INTEGER) + 1"
    )


def reset(conn: sqlite3.Connection) -> None:
    """Delete the owner and end all sessions in the caller's transaction."""
    conn.execute("DELETE FROM owner")
    end_sessions(conn)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


# The OWASP minimum. One call needs 128 MiB of memory. The admin runs 2 calls at most.
SCRYPT = {"n": 2**17, "r": 8, "p": 1}
SCRYPT_MAXMEM = 256 * 1024 * 1024


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, maxmem=SCRYPT_MAXMEM, **SCRYPT)
    params = "$".join(str(value) for value in SCRYPT.values())
    return f"scrypt${params}${_b64(salt)}${_b64(digest)}"


def needs_rehash(stored: str) -> bool:
    """True when the stored hash has other scrypt params than hash_password."""
    return stored.split("$")[1:4] != [str(value) for value in SCRYPT.values()]


def replace_hash(conn: sqlite3.Connection, old: str, new: str) -> None:
    """Store the new hash only if the owner still has the old hash. A newer password wins."""
    conn.execute("UPDATE owner SET password_hash = ? WHERE password_hash = ?", (new, old))


def verify_password(password: str, stored: str) -> bool:
    """Compare in constant time. A malformed stored hash fails.

    A password with no UTF-8 form (a lone surrogate) also fails: UnicodeEncodeError is a ValueError.
    """
    try:
        _, n, r, p, salt, digest = stored.split("$")
        salt_raw = base64.b64decode(salt)
        given = hashlib.scrypt(
            password.encode(), salt=salt_raw, n=int(n), r=int(r), p=int(p), maxmem=SCRYPT_MAXMEM
        )
        return hmac.compare_digest(given, base64.b64decode(digest))
    except (ValueError, OverflowError):
        return False
