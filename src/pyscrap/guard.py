"""The target guard. It refuses a URL or a host in a private network (LAN, tailnet, localhost)."""

import asyncio
import ipaddress
import socket
import unicodedata
from typing import cast
from urllib.parse import urlsplit

from . import clock
from .config import settings

# A host answer expires, so a host that rebinds to a private address is checked again.
HOST_TTL = 60
HOST_CACHE_MAX = 10_000
# host -> (addresses, expiry time as a Unix timestamp)
_host_ok: dict[str, tuple[list[str], float]] = {}


class ForbiddenTarget(Exception):
    """The target URL is not allowed. The API answers 400."""


# IPv4-compatible, SIIT and NAT64 addresses hold an IPv4 address in their last 32 bits.
EMBEDS_IPV4 = [ipaddress.ip_network(n) for n in ("::/96", "::ffff:0:0:0/96", "64:ff9b::/96")]


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and any(ip in net for net in EMBEDS_IPV4):
        ip = ipaddress.IPv4Address(ip.packed[12:])
    elif ip.version == 6:
        ip = ip.sixtofour or ip.ipv4_mapped or ip
    site_local = ip.version == 6 and ip.is_site_local
    return ip.is_global and not ip.is_multicast and not site_local


def is_global(addresses: list[str]) -> bool:
    """Return True when there is an address and each address is public."""
    return bool(addresses) and all(_public(a) for a in addresses)


def url_problem(url: str) -> str | None:
    r"""Return why the URL is not valid for a fetch, or None when it is valid.

    Python and the browsers (WHATWG rules) can read a different host from one URL.
    For example, Chromium reads `http://127.0.0.1\@example.com/` as a URL to 127.0.0.1.
    This function refuses the characters and hosts that cause such a difference.
    """
    if any(c == "\\" or c.isspace() or unicodedata.category(c) == "Cc" for c in url):
        return "The URL has a backslash, a space or a control character. Percent-encode it"
    try:
        parts = urlsplit(url)
    except ValueError:
        return "The URL is not valid"
    if parts.scheme not in ("http", "https"):
        hint = "" if "://" in url else ". Add https:// to the URL"
        return f"only http and https URLs are allowed: {url}{hint}"
    host = parts.hostname
    if not host:
        return "The URL has no host"
    try:
        port = parts.port
    except ValueError:
        port = 0
    if port == 0:
        return "The URL has a port that is not valid. Use a port from 1 to 65535"
    try:
        valid_host = "%" not in host and len(host.encode("idna")) <= 253
    except UnicodeError:
        valid_host = False
    # curl and the browsers read "127.0.0.1." as an IPv4 address. getaddrinfo cannot resolve it.
    last = host[:-1].rsplit(".", 1)[-1].lower() if host.endswith(".") else ""
    if last.isdigit() or last.startswith("0x"):
        valid_host = False
    return None if valid_host else "The URL has a host that is not valid"


async def assert_public(url: str) -> None:
    """Refuse a URL that is not valid, not http(s), or that points into a private network."""
    if problem := url_problem(url):
        raise ForbiddenTarget(problem)
    if settings().allow_private:
        return
    # url_problem refuses a URL with no host, so the host is a str.
    host = cast(str, urlsplit(url).hostname)
    if not await _is_public_host(host):
        raise ForbiddenTarget(f"the host {host} is not a public address")


async def resolve(host: str) -> list[str]:
    """Return the addresses of a host. Tests replace this function to answer DNS."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    # The address of AF_INET and AF_INET6 is a str. str() only narrows the type.
    return [str(info[4][0]) for info in infos]


async def public_addresses(host: str) -> list[str]:
    """Return the checked addresses of the host, or [] for an unknown host. Refuse a private host."""
    addresses = await _lookup(host)
    if addresses and not is_global(addresses):
        raise ForbiddenTarget(f"the host {host} is not a public address")
    return addresses


async def resolve_public(host: str) -> str:
    """Return a checked public address of the host. Refuse a private or unknown host."""
    addresses = await public_addresses(host)
    if not addresses:
        raise ForbiddenTarget(f"the host {host} has no address")
    return addresses[0]


async def _is_public_host(host: str) -> bool:
    # An unknown host fails later as a fetch error, not as a forbidden target.
    addresses = await _lookup(host)
    return not addresses or is_global(addresses)


async def _lookup(host: str) -> list[str]:
    """Return the addresses of the host from the cache or from DNS. A failed lookup gives []."""
    now = clock.now().timestamp()
    cached = _host_ok.get(host)
    if cached and cached[1] > now:
        return cached[0]
    try:
        addresses = await resolve(host)
    except OSError:
        return []  # Not kept, so a short DNS failure does not last for the TTL.
    # Insert again at the end, then drop the oldest hosts above the cap.
    _host_ok.pop(host, None)
    _host_ok[host] = (addresses, now + HOST_TTL)
    while len(_host_ok) > HOST_CACHE_MAX:
        del _host_ok[next(iter(_host_ok))]
    return addresses
