"""The target guard: refuse a URL or a host that points into a private network.

The service runs on a home machine. Without this guard, a caller could use it
to read the home LAN, the tailnet or localhost.
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from . import clock
from .config import settings

# A host answer expires, so a host that rebinds to a private address is checked again.
HOST_TTL = 60
HOST_CACHE_MAX = 10_000
# host -> (public, expiry time as a Unix timestamp)
_host_ok: dict[str, tuple[bool, float]] = {}


class ForbiddenTarget(Exception):
    """The target URL is not allowed. The API answers 400."""


def is_global(addresses: list[str]) -> bool:
    """Return True when there is an address and each address is public."""
    return bool(addresses) and all(ipaddress.ip_address(a).is_global for a in addresses)


async def assert_public(url: str) -> None:
    """Refuse a URL that is not http(s) or that points into a private network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ForbiddenTarget(f"only http and https URLs are allowed: {url}")
    if settings().allow_private:
        return
    if not await _is_public_host(parts.hostname):
        raise ForbiddenTarget(f"the host {parts.hostname} is not a public address")


async def resolve(host: str) -> list[str]:
    """Return the addresses of a host. Tests replace this function to answer DNS."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def resolve_public(host: str) -> str:
    """Return a checked public address of the host. Refuse a private or unknown host."""
    try:
        addresses = await resolve(host)
    except OSError as exc:
        raise ForbiddenTarget(f"the host {host} has no address") from exc
    if not is_global(addresses):
        raise ForbiddenTarget(f"the host {host} is not a public address")
    return addresses[0]


async def _is_public_host(host: str) -> bool:
    now = clock.now().timestamp()
    cached = _host_ok.get(host)
    if cached and cached[1] > now:
        return cached[0]
    try:
        addresses = await resolve(host)
    except socket.gaierror:
        # An unknown host fails later as a fetch error, not as a forbidden target.
        return True
    ok = is_global(addresses)
    # Insert again at the end, then drop the oldest hosts above the cap.
    _host_ok.pop(host, None)
    _host_ok[host] = (ok, now + HOST_TTL)
    while len(_host_ok) > HOST_CACHE_MAX:
        del _host_ok[next(iter(_host_ok))]
    return ok
