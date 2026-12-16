"""An HTTP API with the same contract as the ScrapingBee HTML API.

A client of the ScrapingBee HTML API changes only the base URL and the key.
See README.md.
"""

import asyncio
import hmac
import logging
import sqlite3
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

import fastapi
from fastapi import APIRouter, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import clock, cloudflare, config, db, fetch, keyfile, keys, requestlog, static_files
from .admin import auth, routers
from .config import Settings
from .params import ParamError, parse_scrape_params
from .redact import redact
from .scrape import SANDBOX, Outcome, error_response, run_scrape

router = APIRouter()
log = logging.getLogger("pyscrap")
ADMIN_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
ADMIN_BODY_LIMIT = 64 * 1024
PLAYGROUND_BODY_LIMIT = 4 * 1024 * 1024
TOO_LARGE = "The request body is too large."


def boot(settings: Settings) -> Path:
    """Create the data dir, run the migrations, and create the secret key. Return the DB path."""
    settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = settings.db_path
    db.migrate(path)
    keyfile.load_secret_key(settings.data_dir)
    return path


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # serve boots first, so that a failure exits with a clear message. Each step is
    # idempotent. The boot here lets a test client or a bare uvicorn start the app.
    settings = config.of_app(app)
    app.state.db = db.Database(boot(settings))
    app.state.session_key = keyfile.session_key(keyfile.load_secret_key(settings.data_dir))
    requestlog.start(app.state.db)
    yield
    # uvicorn stops new requests before this point. A step that fails does not stop the
    # next steps, so the log drain always runs. The database closes last.
    steps: dict[str, Callable[[], Awaitable[None]]] = {
        "chromium close": fetch.close_browser,
        "camoufox close": cloudflare.close,
        "log drain": lambda: requestlog.stop(timeout=5),
    }
    for name, step in steps.items():
        try:
            await step()
        except Exception as exc:  # noqa: BLE001 - a failed step must not stop the next steps
            log.error("shutdown: %s failed: %s", name, _reason(exc))
    app.state.db.close()


def limit_admin_body(app: ASGIApp) -> ASGIApp:
    """Answer 413 for an admin API body over the limit. Count the bytes as they arrive."""

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/admin/api/"):
            return await app(scope, receive, send)
        limit = PLAYGROUND_BODY_LIMIT if path == "/admin/api/playground" else ADMIN_BODY_LIMIT
        length = dict(scope["headers"]).get(b"content-length", b"0")
        if not length.isdigit() or int(length) > limit:
            return await JSONResponse(auth.problem(TOO_LARGE), 413)(scope, receive, send)
        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                # FastAPI passes an HTTPException from the body read to the admin handler.
                raise fastapi.HTTPException(413, auth.problem(TOO_LARGE))
            return message

        return await app(scope, counted, send)

    return middleware


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. With no settings, each request reads the settings of the environment."""
    app = FastAPI(
        title="pyscrap", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.settings = settings
    # The requests in flight for each database key. One process serves the API.
    app.state.in_flight = Counter()
    # The failed logins of each client IP, for the login limiter.
    app.state.login_failures = {}
    # Each scrypt call holds a worker thread. The limit keeps threads free for the scrape API.
    app.state.scrypt_slots = asyncio.Semaphore(2)
    # Before the http middleware, so that the 413 answer also gets the admin headers.
    app.add_middleware(limit_admin_body)
    app.include_router(router)
    app.include_router(routers.public)
    app.include_router(routers.private)

    @app.exception_handler(HTTPException)
    async def admin_errors(request: Request, exc: HTTPException) -> Response:
        # The scrape API errors have the shape {"message"} and cost 0. This includes the
        # 404 and 405 answers of the router. Every admin error has the shape {"message", "field"}.
        if request.url.path.startswith("/api/"):
            response = error_response(exc.status_code, str(exc.detail))
            response.headers.update(exc.headers or {})
            return response
        if not request.url.path.startswith("/admin/"):
            return await http_exception_handler(request, exc)
        # A FastAPI HTTPException can hold a dict. The starlette type says str.
        detail: object = exc.detail
        body = detail if isinstance(detail, dict) else auth.problem(str(detail))
        return JSONResponse(body, exc.status_code, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def admin_invalid(request: Request, exc: RequestValidationError) -> Response:
        if not request.url.path.startswith("/admin/"):
            return await request_validation_exception_handler(request, exc)
        # Only the message and the field name. The pydantic input can hold a password.
        error = exc.errors()[0]
        names = [part for part in error["loc"] if isinstance(part, str) and part != "body"]
        return JSONResponse(auth.problem(error["msg"], names[-1] if names else ""), 422)

    @app.middleware("http")
    async def sandbox_api(request: Request, call_next: RequestResponseEndpoint) -> Response:
        # This also covers the 404 and 405 answers that never reach run_scrape.
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers.update(SANDBOX)
        elif request.url.path.startswith(("/admin", "/setup")):
            response.headers.update(ADMIN_HEADERS)
        return response

    # After all the routers, because the app fallback serves the paths that no route matches.
    static_files.mount(app)
    return app


def _request_key(request: Request) -> str:
    # The official client sends the key as a Bearer token. The api_key param wins.
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return request.query_params.get("api_key") or (token if scheme.lower() == "bearer" else "")


def _env_label(request: Request, key: str) -> str | None:
    """Return `env:<n>` for the n-th env key (1-based), or None."""
    env_keys = config.of_app(request.app).api_keys
    for n, env_key in enumerate(env_keys, 1):
        # Bytes, because compare_digest refuses a str that is not ASCII.
        if hmac.compare_digest(key.encode(), env_key.encode()):
            return f"env:{n}"
    return None


def _reserve(conn: sqlite3.Connection, key_id: int, month: str, quota: int) -> bool:
    """Add 1 to the usage if the usage is below the quota. One statement, so no race."""
    cursor = conn.execute(
        "INSERT INTO key_usage (key_id, month, count) VALUES (?, ?, 1)"
        " ON CONFLICT (key_id, month) DO UPDATE SET count = count + 1 WHERE count < ?",
        (key_id, month, quota),
    )
    return cursor.rowcount == 1


def _give_back(conn: sqlite3.Connection, key_id: int, month: str) -> None:
    conn.execute(
        "UPDATE key_usage SET count = count - 1 WHERE key_id = ? AND month = ? AND count > 0",
        (key_id, month),
    )


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/v1")
@router.get("/api/v1/")
async def scrape(request: Request) -> Response:
    params = request.query_params
    key = None
    # An env key has no limits. Else the key must be in the database and not revoked.
    if not (token := _request_key(request)):
        return error_response(401, "Invalid api_key")
    if not (label := _env_label(request, token)):
        key = await request.app.state.db.read(lambda conn: keys.find(conn, token))
        if key is None:
            return error_response(401, "Invalid api_key")
        if key.monthly_quota is not None and key.used >= key.monthly_quota:
            return error_response(401, f"Monthly API calls limit reached: {key.monthly_quota}")
        label = key.name

    try:
        p = parse_scrape_params(params)
    except ParamError as exc:
        return error_response(400, str(exc))

    # ScrapingBee forwards a header named Spb-X to the target as X. A routing or framing
    # header, for example Host or Content-Length, is not forwarded.
    headers: dict[str, str] = {}
    if p.forward_headers:
        headers = {
            name[4:]: value
            for name, value in request.headers.items()
            if name.lower().startswith("spb-") and fetch.forwardable(name[4:])
        }

    # The slot comes after all validation. No await comes before the try.
    in_flight = request.app.state.in_flight
    if key is not None:
        if key.max_concurrency is not None and in_flight[key.id] >= key.max_concurrency:
            return error_response(429, "Too many concurrent requests")
        in_flight[key.id] += 1
    outcome = None
    database = request.app.state.db
    # A key with a quota reserves 1 unit before the fetch, so parallel requests
    # cannot go past the quota. The unit goes back if the target did not answer.
    reserved = None
    try:
        if key is not None and key.monthly_quota is not None:
            month = clock.month()
            if not await database.write(
                partial(_reserve, key_id=key.id, month=month, quota=key.monthly_quota)
            ):
                return error_response(401, f"Monthly API calls limit reached: {key.monthly_quota}")
            reserved = month
        key_id = key.id if key else None
        outcome = await run_scrape(p, headers, label, key_id, database=database)
        return outcome.response
    finally:
        if key is not None:
            in_flight[key.id] -= 1
            await _count_usage(database, key.id, reserved, outcome)


async def _count_usage(
    database: db.Database, key_id: int, reserved: str | None, outcome: Outcome | None
) -> None:
    """Give back the reserved unit when the target did not answer. Else count an answer."""
    # Only a target answer counts. The write is awaited, not queued.
    answered = outcome is not None and outcome.answered
    try:
        if reserved and not answered:
            await database.write(partial(_give_back, key_id=key_id, month=reserved))
        elif answered and not reserved:
            await db.add_usage(database, key_id)
    except Exception as exc:  # noqa: BLE001 - the caller still gets the target answer
        # The log has the id, not the key, and no traceback.
        log.error("usage write failed key_id=%s: %s", key_id, _reason(exc))


def _reason(exc: Exception) -> str:
    """The first line of the error, redacted, for one log line."""
    return redact((str(exc) or type(exc).__name__).splitlines()[0])


# uvicorn serves this app: `pyscrap.app:app`.
app = create_app()
