"""The keys API: list, create, and revoke."""

from typing import Annotated, TypedDict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ValidationError, ValidatorFunctionWrapHandler, WrapValidator
from pydantic_core import PydanticCustomError

from .. import clock, keys
from . import auth

router = APIRouter()
# keys.COLUMNS has no hash, so the list cannot show it.
LIST = (
    f"SELECT {keys.COLUMNS}, COALESCE(u.count, 0) AS used FROM api_keys"  # noqa: S608 (a constant)
    " LEFT JOIN key_usage u ON u.key_id = api_keys.id AND u.month = ? ORDER BY api_keys.id"
)


def _number(value: object, handler: ValidatorFunctionWrapHandler) -> int | None:
    # keys.create checks the range. Here, a value that is not an int gets the same text.
    try:
        number: int | None = handler(value)
    except ValidationError:
        raise PydanticCustomError("number", keys.BAD_NUMBER) from None
    return number


Number = Annotated[int | None, WrapValidator(_number)]


class KeyFields(TypedDict):
    id: int
    name: str
    prefix: str
    monthly_quota: int | None
    max_concurrency: int | None
    created_at: str
    revoked_at: str | None
    last_used_at: str | None


class KeyRow(KeyFields):
    used: int  # The usage of the current UTC month.


class CreatedKey(KeyFields):
    key: str


class NewKey(BaseModel):
    name: str
    monthly_quota: Number = None
    max_concurrency: Number = None


@router.get("/keys")
async def list_keys(request: Request) -> list[KeyRow]:
    month = clock.month()
    # LIST selects the KeyRow columns.
    found: list[KeyRow] = await request.app.state.db.read(
        lambda conn: keys.rows(conn, LIST, (month,))
    )
    return found


@router.post("/keys", status_code=201)
async def create_key(body: NewKey, request: Request) -> CreatedKey:
    """Only this answer holds the full key."""
    try:
        created: CreatedKey = await request.app.state.db.write(
            lambda conn: keys.create(conn, body.name, body.monthly_quota, body.max_concurrency)
        )
    except keys.KeyInputError as exc:
        raise HTTPException(422, auth.problem(str(exc), exc.field)) from None
    return created


@router.post("/keys/{key_id}/revoke", status_code=204)
async def revoke_key(key_id: auth.Id, request: Request) -> None:
    try:
        await request.app.state.db.write(lambda conn: keys.revoke(conn, str(key_id)))
    except keys.UnknownKey:
        raise HTTPException(404, f"No key has the id {key_id}.") from None
