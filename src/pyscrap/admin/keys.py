"""The keys API: list, create, and revoke (PRD T-051)."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import clock, keys
from . import auth

router = APIRouter()
# keys.COLUMNS has no hash, so the list cannot show it.
LIST = (
    f"SELECT {keys.COLUMNS}, COALESCE(u.count, 0) AS used FROM api_keys"
    " LEFT JOIN key_usage u ON u.key_id = api_keys.id AND u.month = ? ORDER BY api_keys.id"
)


class NewKey(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    monthly_quota: int | None = Field(None, ge=1, le=auth.MAX_INT)
    max_concurrency: int | None = Field(None, ge=1, le=auth.MAX_INT)


@router.get("/keys")
async def list_keys(request: Request) -> list[dict]:
    month = clock.month()
    return await request.app.state.db.read(lambda conn: keys._rows(conn, LIST, (month,)))


@router.post("/keys", status_code=201)
async def create_key(body: NewKey, request: Request) -> dict:
    """Only this answer holds the full key."""
    if body.name == "playground" or body.name.startswith("env:"):  # The log uses these labels.
        raise HTTPException(
            422, {"message": "The log uses this name. Use another name.", "field": "name"}
        )
    return await request.app.state.db.write(
        lambda conn: keys.create(conn, body.name, body.monthly_quota, body.max_concurrency)
    )


@router.post("/keys/{key_id}/revoke", status_code=204)
async def revoke_key(key_id: auth.Id, request: Request) -> None:
    try:
        await request.app.state.db.write(lambda conn: keys.revoke(conn, str(key_id)))
    except keys.UnknownKey:
        raise HTTPException(404, f"No key has the id {key_id}.") from None
