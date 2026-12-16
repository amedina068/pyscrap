"""The proxies API and the connection test. Answers show `display`, never the URL."""

import ipaddress
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import TypedDict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, field_validator
from pydantic_core import PydanticCustomError

from .. import clock, config, fetch, guard, keys, proxies
from . import auth

router = APIRouter()
CHECK_TIMEOUT = 15.0
AUTH_FAILED = "Proxy authentication failed"
SAVE_CHECK = "UPDATE proxies SET last_check_at = ?, last_check_ok = ?, last_check_error = ?, last_exit_ip = ?, last_check_latency_ms = ? WHERE id = ?"


class CheckResult(TypedDict):
    ok: bool
    exit_ip: str | None
    latency_ms: int
    reason: str | None


class ProxyBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    label: str
    url: str | None = None  # An edit with no url keeps the URL.
    country: str | None = None
    premium: bool = False

    @field_validator("label")
    @classmethod
    def _label(cls, label: str) -> str:
        # The same rules and words as the key names.
        if not label:
            raise PydanticCustomError("label", "Type a label.")
        if len(label) > 100:
            raise PydanticCustomError("label", "Use 100 characters or fewer.")
        if any(keys.hidden(char) for char in label):
            message = "Remove the control and invisible characters from the label."
            raise PydanticCustomError("label", message)
        return label

    @field_validator("country")
    @classmethod
    def _two_letters(cls, country: str | None) -> str | None:
        if country is None or (len(country) == 2 and country.isascii() and country.isalpha()):
            return country
        raise PydanticCustomError("country", "Use two letters, for example us.")


class ProxyChange(ProxyBody):
    enabled: bool = True


def _missing(proxy_id: int) -> HTTPException:
    return HTTPException(404, f"No proxy has the id {proxy_id}.")


async def _row(request: Request, proxy_id: int) -> proxies.ProxyRow:
    for row in await proxies.list_proxies(request.app.state.db):
        if row.id == proxy_id:
            return row
    raise _missing(proxy_id)


@router.get("/proxies")
async def list_all(request: Request) -> list[proxies.ProxyRow]:
    return await proxies.list_proxies(request.app.state.db)


@contextmanager
def _url_errors() -> Iterator[None]:
    try:
        yield
    except proxies.ProxyURLError as exc:
        raise HTTPException(422, auth.problem(str(exc), "url")) from None


@router.post("/proxies", status_code=201)
async def add(body: ProxyBody, request: Request) -> proxies.ProxyRow:
    with _url_errors():
        proxy_id = await proxies.add(
            request.app.state.db, body.label, body.url or "", body.country, premium=body.premium
        )
    return await _row(request, proxy_id)


@router.put("/proxies/{proxy_id}")
async def edit(proxy_id: auth.Id, body: ProxyChange, request: Request) -> proxies.ProxyRow:
    with _url_errors():
        await proxies.edit(
            request.app.state.db,
            proxy_id,
            body.label,
            body.country,
            premium=body.premium,
            enabled=body.enabled,
            url=body.url,
        )
    return await _row(request, proxy_id)


@router.delete("/proxies/{proxy_id}", status_code=204)
async def delete(proxy_id: auth.Id, request: Request) -> None:
    if not await proxies.delete(request.app.state.db, proxy_id):
        raise _missing(proxy_id)


@router.post("/proxies/{proxy_id}/test")
async def test(proxy_id: auth.Id, request: Request) -> CheckResult:
    """Fetch proxy_check_url through the proxy. Store and return the result, never the body."""
    database = request.app.state.db
    try:
        url = await proxies.url_of(database, proxy_id)
    except proxies.PoolError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    if url is None:
        raise _missing(proxy_id)
    started = time.monotonic()
    check_url = config.of_app(request.app).proxy_check_url
    exit_ip, reason = await _check(fetch.Proxy(proxy_id, url), check_url)
    latency = round((time.monotonic() - started) * 1000)
    values = (clock.iso(clock.now()), exit_ip is not None, reason, exit_ip, latency, proxy_id)
    await database.write(lambda conn: conn.execute(SAVE_CHECK, values))
    return {"ok": exit_ip is not None, "exit_ip": exit_ip, "latency_ms": latency, "reason": reason}


async def _check(proxy: fetch.Proxy, check_url: str) -> tuple[str | None, str | None]:
    """Return (exit IP, None) or (None, reason). fetch_http runs assert_public on check_url."""
    try:
        result = await fetch.fetch_http(check_url, {}, CHECK_TIMEOUT, proxy=proxy)
    except guard.ForbiddenTarget:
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
