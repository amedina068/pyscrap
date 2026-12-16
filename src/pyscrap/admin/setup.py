"""The setup routes. routers.public serves them. They work only while no owner exists."""

import asyncio
from functools import partial
from typing import NotRequired, TypedDict

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import config, owner
from . import auth


class SetupBody(BaseModel):
    # Defaults, so that a missing field gets the same answer as a wrong value.
    token: str = Field("", max_length=128)
    password: str = ""


class SetupStatus(TypedDict):
    needs_setup: bool
    token_ok: NotRequired[bool]
    message: NotRequired[str]


OWNER_EXISTS = "This instance already has an owner. Log in with the password."


async def setup_status(request: Request, token: str | None = None) -> SetupStatus:
    """With a token, also say if the setup form can use it, so the page can check it first."""
    needs_setup = not await request.app.state.db.read(owner.exists)
    if token is None:
        return {"needs_setup": needs_setup}
    data_dir = config.of_app(request.app).data_dir
    message = owner.token_problem(data_dir, token) if needs_setup else OWNER_EXISTS
    if message is None:
        return {"needs_setup": True, "token_ok": True}
    return {"needs_setup": needs_setup, "token_ok": False, "message": message}


async def setup(body: SetupBody, request: Request) -> Response:
    database = request.app.state.db
    data_dir = config.of_app(request.app).data_dir
    if await database.read(owner.exists):
        raise HTTPException(409, auth.problem(OWNER_EXISTS, "token"))
    if message := owner.token_problem(data_dir, body.token):
        raise HTTPException(403, auth.problem(message, "token"))
    if message := owner.password_problem(body.password):
        raise HTTPException(422, auth.problem(message, "password"))
    async with request.app.state.scrypt_slots:
        password_hash = await asyncio.to_thread(owner.hash_password, body.password)
    # Two requests can pass the read above. The write transaction lets only one add the owner.
    epoch = await database.write(partial(owner.create, password_hash=password_hash))
    if epoch is None:
        raise HTTPException(409, auth.problem(OWNER_EXISTS, "token"))
    owner.remove_token(data_dir)
    response = Response(status_code=204)
    auth.start_session(request, response, epoch)
    return response
