"""The public setup routes. They work only while no owner exists."""

import asyncio
from functools import partial

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import owner
from . import auth

router = APIRouter(prefix="/admin/api")


class SetupBody(BaseModel):
    # Defaults, so that a missing field gets the same answer as a wrong value.
    token: str = ""
    password: str = ""


def problem(status: int, message: str, field: str) -> JSONResponse:
    return JSONResponse({"message": message, "field": field}, status_code=status)


OWNER_EXISTS = "This instance already has an owner. Log in with the password."


@router.get("/setup/status")
async def setup_status(request: Request) -> dict[str, bool]:
    return {"needs_setup": not await request.app.state.db.read(owner.exists)}


@router.post("/setup")
async def setup(body: SetupBody, request: Request) -> Response:
    database = request.app.state.db
    data_dir = auth.config_of(request.app).data_dir
    if await database.read(owner.exists):
        return problem(409, OWNER_EXISTS, "token")
    if not owner.token_ok(data_dir, body.token):
        return problem(403, owner.INVALID_LINK, "token")
    if not owner.MIN_PASSWORD <= len(body.password) <= owner.MAX_PASSWORD:
        return problem(400, owner.PASSWORD_LENGTH, "password")
    password_hash = await asyncio.to_thread(owner.hash_password, body.password)
    # Two requests can pass the read above. The write transaction lets only one add the owner.
    if not await database.write(partial(owner.create, password_hash=password_hash)):
        return problem(409, OWNER_EXISTS, "token")
    owner.remove_token(data_dir)
    response = Response(status_code=204)
    auth.start_session(request, response, await database.read(owner.epoch))
    return response
