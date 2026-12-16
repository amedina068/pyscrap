"""The log API: keyset pages of request_log and the key labels."""

import sqlite3
from typing import Annotated, TypedDict, cast
from urllib.parse import urlsplit

from fastapi import APIRouter, Query, Request

from .. import config, keys, requestlog

router = APIRouter()
PAGE = 50
# A filter with two or more parts can match no row in millions. It reads one id window.
WINDOW = 100_000


class LogRow(TypedDict):
    id: int
    created_at: str
    key_id: int | None
    key_label: str
    host: str
    url: str
    render_js: int
    transport: str
    proxy_id: int | None
    status: int
    kind: str
    duration_ms: int
    bytes: int
    error: str | None


class LogPage(TypedDict):
    rows: list[LogRow]
    next_before: int | None


def query(
    before: int | None = None,
    label: str = "",
    host: str = "",
    *,
    errors: bool = False,
    floor: int | None = None,
) -> tuple[str, list[int | str]]:
    """The SQL of one page, newest first, with no COUNT and no OFFSET.

    `status >= 400` is a literal, so the partial index request_log_err can serve it.
    """
    filters = [("id < ?", before), ("id >= ?", floor), ("key_label = ?", label), ("host = ?", host)]
    where = [sql for sql, value in filters if value] + (["status >= 400"] if errors else [])
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    columns = ", ".join(["id", *requestlog.COLUMNS])
    sql = f"SELECT {columns} FROM request_log{clause} ORDER BY id DESC LIMIT {PAGE}"  # noqa: S608 (constants)
    return sql, [value for _, value in filters if value]


@router.get("/log")
async def page(
    request: Request,
    before: Annotated[int | None, Query(ge=1, le=keys.MAX_INT)] = None,
    label: str = "",
    host: str = "",
    *,
    errors: bool = False,
) -> LogPage:
    host = _host(host)
    found: LogPage = await request.app.state.db.read(
        lambda conn: _page(conn, before, label, host, errors=errors)
    )
    return found


def _host(text: str) -> str:
    """The host name as request_log stores it: lowercase, from a URL, with no trailing dot."""
    text = text.strip()
    try:
        name = urlsplit(text if "://" in text else f"//{text}").hostname
    except ValueError:  # A bad IPv6 literal, for example "[x".
        return text.lower()
    return (name or "").rstrip(".")


def _page(
    conn: sqlite3.Connection, before: int | None, label: str, host: str, *, errors: bool
) -> LogPage:
    floor = None
    if sum(map(bool, (label, host, errors))) > 1:
        top = (
            before or conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM request_log").fetchone()[0]
        )
        before, floor = top, max(top - WINDOW, 1)
    sql, args = query(before, label, host, errors=errors, floor=floor)
    # The query selects the LogRow columns, so each row is a LogRow.
    rows = cast("list[LogRow]", keys.rows(conn, sql, tuple(args)))
    # A short page of a window goes on below the window floor.
    end = floor if floor and floor > 1 else None
    return {"rows": rows, "next_before": rows[-1]["id"] if len(rows) == PAGE else end}


@router.get("/log/labels")
async def labels(request: Request) -> list[str]:
    """It never runs DISTINCT on request_log, which can hold millions of rows."""
    sql = "SELECT DISTINCT name FROM api_keys ORDER BY name"
    names = await request.app.state.db.read(lambda conn: [n for (n,) in conn.execute(sql)])
    env = range(1, len(config.of_app(request.app).api_keys) + 1)
    return [*names, *(f"env:{n}" for n in env), "playground"]
