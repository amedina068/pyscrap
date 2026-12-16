"""The admin session: a signed cookie with `iat` and the session epoch."""

import base64
import hashlib
import hmac
import ipaddress
import json
import math
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import HTTPException, Path, Request, Response

from .. import clock, config, owner

COOKIE = "pyscrap_session"
SESSION_LIFE = timedelta(days=7)


def problem(message: str, field: str = "") -> dict[str, str]:
    """The body of every admin 4xx answer."""
    return {"message": message, "field": field}


LOG_IN_FIRST = problem("Log in first.")
BAD_ORIGIN = problem(
    "The Origin did not match the Host (a reverse proxy must pass the original Host header)."
)
BAD_HOST = problem("pyscrap does not accept this host name. Add the name to PYSCRAP_ALLOWED_HOSTS.")
WRONG_PASSWORD = "Wrong password."  # noqa: S105 (an error text, not a password)
LAST_TRY = "Wrong password. One more wrong try blocks the login for 15 minutes."
WRITES = ("POST", "PUT", "PATCH", "DELETE")
MAX_FAILURES = 5
FAILURE_WINDOW = timedelta(minutes=15)
MAX_CLIENTS = 10_000
from ..keys import MAX_INT  # noqa: E402 (the domain owns the SQLite INTEGER limit)

Id = Annotated[int, Path(ge=1, le=MAX_INT)]


def _host_name(host: str) -> str | None:
    """The lowercase name or IP of a Host value without the port. None if it is not valid."""
    if not host or any(char in host for char in "@/\\?# "):
        return None
    try:
        parts = urlsplit(f"//{host}")
        _ = parts.port  # This raises ValueError for a port that is not valid.
    except ValueError:
        return None
    return parts.hostname


def host_allowed(host: str, allowed_hosts: str) -> bool:
    """A DNS-rebinding page sends its own name. It cannot send an IP or localhost."""
    name = _host_name(host)
    if name is None:
        return False
    if name == "localhost":
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return name in {_host_name(entry.strip()) for entry in allowed_hosts.split(",")}
    return True


def _schemes(request: Request) -> tuple[str, ...]:
    """Uvicorn applies X-Forwarded-Proto only from FORWARDED_ALLOW_IPS.

    A different value shows a proxy that pyscrap does not trust. Then the scheme is not known.
    """
    forwarded = request.headers.get("x-forwarded-proto")
    if forwarded is not None and forwarded != request.url.scheme:
        return ("http", "https")
    return (request.url.scheme,)


async def check_origin(request: Request) -> None:
    """The CSRF rule and the DNS-rebinding rule for each write."""
    if request.method not in WRITES:
        return
    host = request.headers.get("host", "")
    if not host_allowed(host, config.of_app(request.app).allowed_hosts):
        raise HTTPException(421, BAD_HOST)
    origin = request.headers.get("origin", "")
    if origin not in {f"{scheme}://{host.lower()}" for scheme in _schemes(request)}:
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


def retry_after(failures: dict[str, list[datetime]], ip: str) -> int:
    """The seconds until the login of a client opens. 0 if it is open now."""
    recent = _recent(failures, ip)
    if len(recent) < MAX_FAILURES:
        return 0
    opens = recent[-MAX_FAILURES] + FAILURE_WINDOW
    return max(1, math.ceil((opens - clock.now()).total_seconds()))


def too_many(seconds: int) -> HTTPException:
    minutes = math.ceil(seconds / 60)
    unit = "minute" if minutes == 1 else "minutes"
    text = f"Too many failed attempts. Try again in {minutes} {unit}."
    return HTTPException(429, problem(text), headers={"Retry-After": str(seconds)})


def add_failure(failures: dict[str, list[datetime]], ip: str) -> int:
    """Record a failed login and return the recent failures.

    At the cap, forget the client with the oldest last failure.
    """
    recent = _recent(failures, ip)
    failures.pop(ip, None)
    if len(failures) >= MAX_CLIENTS:
        del failures[next(iter(failures))]
    failures[ip] = [*recent, clock.now()]
    return len(failures[ip])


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
