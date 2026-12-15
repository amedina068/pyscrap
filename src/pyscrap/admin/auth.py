"""The admin session: a signed cookie with `iat` and the session epoch."""

import base64
import hashlib
import hmac
import ipaddress
import json
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import HTTPException, Path, Request, Response

from .. import clock, owner

COOKIE = "pyscrap_session"
SESSION_LIFE = timedelta(days=7)


def problem(message: str, field: str = "") -> dict[str, str]:
    """The body of every admin 4xx answer."""
    return {"message": message, "field": field}


LOG_IN_FIRST = problem("Log in first.")
BAD_ORIGIN = problem(
    "The Origin did not match the Host (a reverse proxy must pass the original Host header)."
)
TOO_MANY = "Too many failed attempts. Try again in 15 minutes."
MAX_FAILURES = 5
FAILURE_WINDOW = timedelta(minutes=15)
MAX_CLIENTS = 10_000
from ..keys import MAX_INT  # noqa: E402 (the domain owns the SQLite INTEGER limit)

Id = Annotated[int, Path(ge=1, le=MAX_INT)]


async def check_origin(request: Request) -> None:
    """The CSRF rule. The scheme is not compared, because a TLS proxy can sit in front."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        netloc = urlsplit(request.headers.get("origin", "")).netloc.lower()
        if not netloc or netloc != request.headers.get("host", "").lower():
            raise HTTPException(403, BAD_ORIGIN)


def client_key(host: str) -> str:
    """The limiter key: the /64 network of an IPv6 client, else the address."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv4Address):
        return host
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    # One IPv6 client usually gets a whole /64, so a new address is not a new client.
    return str(ipaddress.IPv6Network((int(address), 64), strict=False))


def _recent(failures: dict[str, list[datetime]], ip: str) -> list[datetime]:
    return [at for at in failures.get(ip, []) if clock.now() - at < FAILURE_WINDOW]


def blocked(failures: dict[str, list[datetime]], ip: str) -> bool:
    return len(_recent(failures, ip)) >= MAX_FAILURES


def add_failure(failures: dict[str, list[datetime]], ip: str) -> None:
    """Record a failed login. At the cap, forget the client with the oldest last failure."""
    recent = _recent(failures, ip)
    failures.pop(ip, None)
    if len(failures) >= MAX_CLIENTS:
        del failures[next(iter(failures))]
    failures[ip] = [*recent, clock.now()]


def _mac(key: bytes, body: str) -> str:
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def start_session(request: Request, response: Response, epoch: int) -> None:
    payload = json.dumps({"iat": int(clock.now().timestamp()), "epoch": epoch})
    body = base64.urlsafe_b64encode(payload.encode()).decode()
    value = f"{body}.{_mac(request.app.state.session_key, body)}"
    max_age = int(SESSION_LIFE.total_seconds())
    secure = request.url.scheme == "https"
    response.set_cookie(
        COOKIE, value, max_age=max_age, httponly=True, samesite="strict", secure=secure
    )


async def require_session(request: Request) -> None:
    """The dependency of the private router. A bad, old or ended session gets 401."""
    body, _, mac = request.cookies.get(COOKIE, "").rpartition(".")
    if not hmac.compare_digest(mac.encode(), _mac(request.app.state.session_key, body).encode()):
        raise HTTPException(401, LOG_IN_FIRST)
    # Only this server can sign, so a cookie with a good MAC has the payload of start_session.
    payload = json.loads(base64.urlsafe_b64decode(body))
    epoch = await request.app.state.db.read(owner.epoch)
    too_old = clock.now().timestamp() - payload["iat"] > SESSION_LIFE.total_seconds()
    if too_old or payload["epoch"] != epoch:
        raise HTTPException(401, LOG_IN_FIRST)
