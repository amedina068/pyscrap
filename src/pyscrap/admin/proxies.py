"""The proxies API and the connection test (PLAN 4.6). Answers show `display`, never the URL."""

import ipaddress
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import clock, fetch, proxies
from . import auth

router = APIRouter()
CHECK_TIMEOUT = 15.0
AUTH_FAILED = "Proxy authentication failed"
SAVE_CHECK = "UPDATE proxies SET last_check_at = ?, last_check_ok = ?, last_check_error = ?, last_exit_ip = ?, last_check_latency_ms = ? WHERE id = ?"


class ProxyBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$")
    url: str | None = None  # An edit with no url keeps the URL.
    country: str | None = Field(None, pattern=r"^[A-Za-z]{2}$")
    premium: bool = False


class ProxyChange(ProxyBody):
    enabled: bool = True


def _missing(proxy_id: int) -> HTTPException:
    return HTTPException(404, f"No proxy has the id {proxy_id}.")


async def _row(request: Request, proxy_id: int) -> dict:
    for row in await proxies.list_proxies(request.app.state.db):
        if row.id == proxy_id:
            return asdict(row)
    raise _missing(proxy_id)


@router.get("/proxies")
async def list_all(request: Request) -> list[dict]:
    return [asdict(row) for row in await proxies.list_proxies(request.app.state.db)]


@contextmanager
def _url_errors() -> Iterator[None]:
    try:
        yield
    except proxies.ProxyURLError as exc:
        raise HTTPException(400, {"message": str(exc), "field": "url"}) from None


@router.post("/proxies", status_code=201)
async def add(body: ProxyBody, request: Request) -> dict:
    with _url_errors():
        proxy_id = await proxies.add(
            request.app.state.db, body.label, body.url or "", body.country, body.premium
        )
    return await _row(request, proxy_id)


@router.put("/proxies/{proxy_id}")
async def edit(proxy_id: auth.Id, body: ProxyChange, request: Request) -> dict:
    args = (body.label, body.country, body.premium, body.enabled, body.url)
    with _url_errors():
        await proxies.edit(request.app.state.db, proxy_id, *args)
    return await _row(request, proxy_id)


@router.delete("/proxies/{proxy_id}", status_code=204)
async def delete(proxy_id: auth.Id, request: Request) -> None:
    if not await proxies.delete(request.app.state.db, proxy_id):
        raise _missing(proxy_id)


@router.post("/proxies/{proxy_id}/test")
async def test(proxy_id: auth.Id, request: Request) -> dict:
    """Fetch proxy_check_url through the proxy. Store and return the result, never the body."""
    database = request.app.state.db
    sql = "SELECT url_encrypted FROM proxies WHERE id = ?"
    found = await database.read(lambda conn: conn.execute(sql, (proxy_id,)).fetchone())
    if found is None:
        raise _missing(proxy_id)
    if (url := proxies._decrypt(proxies._fernet(database.path.parent), found[0])) is None:
        raise HTTPException(409, proxies.UNREADABLE)
    started = time.monotonic()
    check_url = auth.config_of(request.app).proxy_check_url
    exit_ip, reason = await _check(fetch.Proxy(proxy_id, url), check_url)
    latency = round((time.monotonic() - started) * 1000)
    values = (clock.iso(clock.now()), exit_ip is not None, reason, exit_ip, latency, proxy_id)
    await database.write(lambda conn: conn.execute(SAVE_CHECK, values))
    return {"ok": exit_ip is not None, "exit_ip": exit_ip, "latency_ms": latency, "reason": reason}


async def _check(proxy: fetch.Proxy, check_url: str) -> tuple[str | None, str | None]:
    """Return (exit IP, None) or (None, reason). fetch_http runs assert_public on check_url."""
    try:
        result = await fetch.fetch_http(check_url, {}, CHECK_TIMEOUT, proxy=proxy)
    except fetch.ForbiddenTarget:
        return None, "The proxy check URL is not a public address"
    except fetch.FetchError as exc:  # wrap_error already hid the password.
        if exc.kind == fetch.TIMEOUT:
            return None, f"Timed out after {CHECK_TIMEOUT:g} s"
        if "response 407" in str(exc):  # curl: "CONNECT tunnel failed, response 407"
            return None, AUTH_FAILED
        # curl error 7: the proxy did not accept the connection.
        return None, "Connection refused" if "curl: (7)" in str(exc) else str(exc)
    if result.status == 407:
        return None, AUTH_FAILED
    if result.status >= 400:
        return None, f"The proxy check URL answered {result.status}"
    text = (result.text or "").strip()
    with suppress(ValueError, KeyError, TypeError):
        text = json.loads(text)["ip"]  # ipify answers {"ip": "..."}
    with suppress(ValueError):
        return str(ipaddress.ip_address(str(text).strip())), None
    return None, "The proxy check URL did not answer with an IP address"
