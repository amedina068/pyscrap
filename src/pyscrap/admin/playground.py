"""The playground: one scrape from the admin session, with no API key."""

import time
from typing import TypedDict

from fastapi import APIRouter, HTTPException, Request

from .. import fetch
from ..params import ParamError, parse_scrape_params
from ..scrape import run_scrape

router = APIRouter()
MAX_BODY = 2 * 1024 * 1024


class PlaygroundResult(TypedDict):
    status: int
    headers: dict[str, str]
    duration_ms: int
    body: str
    truncated: bool
    binary: bool


def _text(value: str | float | bool) -> str:  # noqa: FBT001 (a value, not a flag)
    return str(value).lower() if isinstance(value, bool) else str(value)


@router.post("/playground")
async def playground(
    params: dict[str, str | int | float | bool], request: Request
) -> PlaygroundResult:
    """The same params and checks as /api/v1. No key, so no quota and no usage count.

    run_scrape keeps the SSRF guard and the global transport limits.
    """
    try:
        p = parse_scrape_params({name: _text(value) for name, value in params.items()})
    except ParamError as exc:
        raise HTTPException(400, str(exc)) from None
    started = time.monotonic()
    outcome = await run_scrape(p, {}, "playground", database=request.app.state.db)
    response, body = outcome.response, outcome.response.body
    content_type = response.headers.get("content-type", "")
    binary = not fetch.is_text(content_type)
    note = f"The target sent {len(body):,} bytes of binary data ({content_type})."
    return {
        "status": response.status_code,
        "headers": {k: v for k, v in response.headers.items() if k.startswith("spb-")},
        "duration_ms": round((time.monotonic() - started) * 1000),
        "body": note if binary else bytes(body[:MAX_BODY]).decode(errors="replace"),
        "truncated": not binary and len(body) > MAX_BODY,
        "binary": binary,
    }
