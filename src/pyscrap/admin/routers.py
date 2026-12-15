"""The admin API routers. Only the routes of the public router work without a session."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from .. import owner
from . import auth, keys, log, playground, proxies, setup

origin = Depends(auth.check_origin)
public = APIRouter(prefix="/admin/api", dependencies=[origin])
private = APIRouter(prefix="/admin/api", dependencies=[origin, Depends(auth.require_session)])
public.add_api_route("/setup/status", setup.setup_status, methods=["GET"])
public.add_api_route("/setup", setup.setup, methods=["POST"])
for module in (keys, log, playground, proxies):
    private.include_router(module.router)
# Each scrypt call holds a worker thread. The limit keeps threads free for the scrape API.
SCRYPT_SLOTS = asyncio.Semaphore(2)


class LoginBody(BaseModel):
    password: str = ""


@public.post("/login")
async def login(body: LoginBody, request: Request) -> Response:
    # uvicorn sets the client from the forwarded headers only for FORWARDED_ALLOW_IPS.
    ip = auth.client_key(request.client.host if request.client else "")
    failures = request.app.state.login_failures
    if auth.blocked(failures, ip):
        raise HTTPException(429, auth.problem(auth.TOO_MANY))
    auth.add_failure(failures, ip)  # Before the first await, so concurrent tries count.
    stored, epoch = await request.app.state.db.read(owner.credentials)
    # The cheap checks come first, so a password of the wrong length never runs scrypt.
    ok = stored is not None and owner.MIN_PASSWORD <= len(body.password) <= owner.MAX_PASSWORD
    if ok:
        async with SCRYPT_SLOTS:
            ok = await asyncio.to_thread(owner.verify_password, body.password, stored)
    if not ok:
        raise HTTPException(401, auth.problem("Wrong password.", "password"))
    failures.get(ip, [None]).pop()  # The cap can drop the IP while scrypt runs.
    response = Response(status_code=204)
    auth.start_session(request, response, epoch)
    return response


@private.get("/session", status_code=204)
async def session() -> Response:
    # require_session answers 401 when the session is missing or ended.
    return Response(status_code=204)


@private.post("/logout")
async def logout(request: Request) -> Response:
    await request.app.state.db.write(owner.end_sessions)
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE)
    return response
