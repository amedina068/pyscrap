"""The log API: keyset pages of request_log and the key labels (PLAN 4.2, 12.3)."""

from fastapi import APIRouter, Query, Request

from .. import keys, requestlog
from . import auth

router = APIRouter()
PAGE = 50


def query(before: int | None = None, label: str = "", host: str = "", errors: bool = False):
    """The SQL of one page, newest first, with no COUNT and no OFFSET.

    `status >= 400` is a literal, so the partial index request_log_err can serve it.
    """
    filters = [("id < ?", before), ("key_label = ?", label), ("host = ?", host)]
    where = [sql for sql, value in filters if value] + (["status >= 400"] if errors else [])
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    columns = ", ".join(["id", *requestlog.COLUMNS])
    sql = f"SELECT {columns} FROM request_log{clause} ORDER BY id DESC LIMIT {PAGE}"
    return sql, [value for _, value in filters if value]


@router.get("/log")
async def page(
    request: Request,
    before: int | None = Query(None, ge=1, le=auth.MAX_INT),
    label: str = "",
    host: str = "",
    errors: bool = False,
) -> dict:
    sql, args = query(before, label, host, errors)
    rows = await request.app.state.db.read(lambda conn: keys._rows(conn, sql, tuple(args)))
    return {"rows": rows, "next_before": rows[-1]["id"] if len(rows) == PAGE else None}


@router.get("/log/labels")
async def labels(request: Request) -> list[str]:
    """It never runs DISTINCT on request_log, which can hold millions of rows."""
    sql = "SELECT DISTINCT name FROM api_keys ORDER BY name"
    names = await request.app.state.db.read(lambda conn: [n for (n,) in conn.execute(sql)])
    env = range(1, len(auth.config_of(request.app).api_keys) + 1)
    return [*names, *(f"env:{n}" for n in env), "playground"]
