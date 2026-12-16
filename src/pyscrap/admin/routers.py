"""The admin API routers. Only the routes of the public router work without a session."""

import asyncio
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel

from .. import owner
from . import auth, keys, log, playground, proxies, setup

origin = Depends(auth.check_origin)
public = APIRouter(prefix="/admin/api", dependencies=[origin])
private = APIRouter(prefix="/admin/api", dependencies=[origin, Depends(auth.require_session)])
public.add_api_route("/setup/status", setup.setup_status, methods=["GET"])
public.add_api_route("/setup", setup.setup, methods=["POST"], status_code=204)
for module in (keys, log, playground, proxies):
    private.include_router(module.router)


class LoginBody(BaseModel):
    # No max_length: it makes pydantic refuse a lone surrogate before the failure count.
    # The body limit and the length check below keep scrypt away from a long password.
    password: str = ""


@public.post("/login", status_code=204)
async def login(body: LoginBody, request: Request) -> Response:
    # uvicorn sets the client from the forwarded headers only for FORWARDED_ALLOW_IPS.
    ip = auth.client_key(request.client.host if request.client else "")
    failures = request.app.state.login_failures
    if wait := auth.retry_after(failures, ip):
        raise auth.too_many(wait)
    # Before the first await, so concurrent tries count.
    count = auth.add_failure(failures, ip)
    stored, epoch = await request.app.state.db.read(owner.credentials)
    # The cheap checks come first, so a password of the wrong length never runs scrypt.
    ok = stored is not None and owner.MIN_PASSWORD <= len(body.password) <= owner.MAX_PASSWORD
    new_hash = None
    if ok:
        async with request.app.state.scrypt_slots:
            ok = await asyncio.to_thread(owner.verify_password, body.password, stored)
            if ok and owner.needs_rehash(stored):
                new_hash = await asyncio.to_thread(owner.hash_password, body.password)
    if new_hash:
        await request.app.state.db.write(partial(owner.replace_hash, old=stored, new=new_hash))
    if not ok:
        text = auth.LAST_TRY if count == auth.MAX_FAILURES - 1 else auth.WRONG_PASSWORD
        raise HTTPException(401, auth.problem(text, "password"))
    failures.get(ip, [None]).pop()  # The cap can drop the IP while scrypt runs.
    response = Response(status_code=204)
    auth.start_session(request, response, epoch)
    return response


@private.get("/session", status_code=204)
async def session() -> Response:
    # require_session answers 401 when the session is missing or ended.
    return Response(status_code=204)


@private.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    await request.app.state.db.write(owner.end_sessions)
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE)
    return response


def openapi() -> dict[str, Any]:
    """The schema of the admin routes. The app does not serve it. scripts/api-types.sh reads it."""
    return get_openapi(
        title="pyscrap admin API", version="1", routes=[*public.routes, *private.routes]
    )
