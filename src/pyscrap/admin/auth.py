"""The admin session: a signed cookie with `iat` and the session epoch."""

import base64
import hashlib
import hmac
import json
from datetime import timedelta

from fastapi import FastAPI, HTTPException, Request, Response

from .. import clock, config, owner
from ..config import Settings

COOKIE = "pyscrap_session"
SESSION_LIFE = timedelta(days=7)
LOG_IN_FIRST = {"message": "Log in first.", "field": ""}


def config_of(app: FastAPI) -> Settings:
    """The settings of the app. With none, the settings of the environment."""
    return app.state.settings or config.settings()


def _mac(key: bytes, body: str) -> str:
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def start_session(request: Request, response: Response, epoch: int) -> None:
    payload = json.dumps({"iat": int(clock.now().timestamp()), "epoch": epoch})
    body = base64.urlsafe_b64encode(payload.encode()).decode()
    value = f"{body}.{_mac(request.app.state.session_key, body)}"
    max_age = int(SESSION_LIFE.total_seconds())
    secure = request.url.scheme == "https"
    response.set_cookie(
        COOKIE, value, max_age=max_age, httponly=True, samesite="strict", secure=secure
    )


async def require_session(request: Request) -> None:
    """The dependency of the private router. A bad, old or ended session gets 401."""
    body, _, mac = request.cookies.get(COOKIE, "").rpartition(".")
    if not hmac.compare_digest(mac.encode(), _mac(request.app.state.session_key, body).encode()):
        raise HTTPException(401, LOG_IN_FIRST)
    # Only this server can sign, so a cookie with a good MAC has the payload of start_session.
    payload = json.loads(base64.urlsafe_b64decode(body))
    epoch = await request.app.state.db.read(owner.epoch)
    too_old = clock.now().timestamp() - payload["iat"] > SESSION_LIFE.total_seconds()
    if too_old or payload["epoch"] != epoch:
        raise HTTPException(401, LOG_IN_FIRST)
