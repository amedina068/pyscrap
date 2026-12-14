"""The admin API routers. Only the routes of the public router work without a session."""

import asyncio

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from .. import owner
from . import auth, setup
from .setup import problem

origin = Depends(auth.check_origin)
public = APIRouter(prefix="/admin/api", dependencies=[origin])
private = APIRouter(prefix="/admin/api", dependencies=[origin, Depends(auth.require_session)])
public.add_api_route("/setup/status", setup.setup_status, methods=["GET"])
public.add_api_route("/setup", setup.setup, methods=["POST"])


class LoginBody(BaseModel):
    password: str = ""


@public.post("/login")
async def login(body: LoginBody, request: Request) -> Response:
    # uvicorn sets the client from the forwarded headers only for FORWARDED_ALLOW_IPS.
    ip, failures = request.client.host if request.client else "", request.app.state.login_failures
    if auth.blocked(failures, ip):
        return problem(429, auth.TOO_MANY, "")
    database = request.app.state.db
    stored = await database.read(owner.password_hash)
    # The cheap checks come first, so a password of the wrong length never runs scrypt.
    fits = stored is not None and owner.MIN_PASSWORD <= len(body.password) <= owner.MAX_PASSWORD
    if not (fits and await asyncio.to_thread(owner.verify_password, body.password, stored)):
        auth.add_failure(failures, ip)
        return problem(401, "Wrong password.", "password")
    response = Response(status_code=204)
    auth.start_session(request, response, await database.read(owner.epoch))
    return response


@private.post("/logout")
async def logout(request: Request) -> Response:
    await request.app.state.db.write(owner.end_sessions)
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE)
    return response
