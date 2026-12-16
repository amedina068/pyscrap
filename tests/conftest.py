"""Shared fixtures for the tests."""

import asyncio
import json
import os
import socket
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import uvicorn
from fastapi.testclient import TestClient
from fixtures.target import TargetServer
from playwright.async_api import async_playwright

from pyscrap import clock, cloudflare, fetch, owner
from pyscrap.app import create_app
from pyscrap.config import Settings, settings
from pyscrap.db import Database, migrate

TEST_KEY = "test-key"


def _chromium_launches() -> bool:
    async def probe() -> None:
        path = Settings(_env_file=None).chromium_path or None
        async with async_playwright() as p:
            browser = await p.chromium.launch(executable_path=path)
            await browser.close()

    try:
        asyncio.run(probe())
    except Exception:
        return False
    return True


def _camoufox_installed() -> bool:
    from camoufox.pkgman import launch_path

    try:
        launch_path()
    except Exception:
        return False
    return True


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Skip the browser tests when a browser is missing. It runs after the -m deselection.

    With PYSCRAP_REQUIRE_BROWSERS=1, a missing browser stops the run with exit code 1.
    """
    # The marker, not the keywords: a keyword can also be a parameter id or a test name.
    browser_items = [item for item in items if item.get_closest_marker("browser")]
    if not browser_items:
        return
    checks = {"Chromium": _chromium_launches(), "Camoufox": _camoufox_installed()}
    missing = [name for name, ok in checks.items() if not ok]
    if not missing:
        return
    reason = f"browser not found: {', '.join(missing)}"
    if os.environ.get("PYSCRAP_REQUIRE_BROWSERS") == "1":
        # The image sets the flag, so a broken browser fails CI and does not skip.
        pytest.exit(f"{reason}. PYSCRAP_REQUIRE_BROWSERS=1 makes this an error.", returncode=1)
    for item in browser_items:
        item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(autouse=True)
def fast_scrypt(request, monkeypatch):
    """Use a small scrypt cost. Tests marked real_scrypt keep the real cost.

    The real cost (N=2^17) takes up to 1.6 s for each hash on a busy machine.
    """
    if request.node.get_closest_marker("real_scrypt") is None:
        monkeypatch.setattr(owner, "SCRYPT", {"n": 2**10, "r": 8, "p": 1})


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Give each test clean settings and clean module state.

    The settings ignore .env and the PYSCRAP_* variables of the shell.
    PYSCRAP_CHROMIUM_PATH stays, because the browser tests use it.
    """
    for name in list(os.environ):
        if name.startswith("PYSCRAP_") and name != "PYSCRAP_CHROMIUM_PATH":
            monkeypatch.delenv(name)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("PYSCRAP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PYSCRAP_ALLOW_PRIVATE", "true")
    # The test clients send the Host "testserver", which is not an IP address.
    monkeypatch.setenv("PYSCRAP_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("PYSCRAP_API_KEYS", json.dumps([TEST_KEY]))
    settings.cache_clear()

    fetch.reset_state()
    cloudflare.reset_state()
    yield
    settings.cache_clear()


class FrozenClock:
    def __init__(self) -> None:
        self.at = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **delta: float) -> None:
        self.at += timedelta(**delta)


@pytest.fixture
def frozen_clock(monkeypatch) -> FrozenClock:
    """Freeze clock.now(). Code must call clock.now(), not a copy of now."""
    frozen = FrozenClock()
    monkeypatch.setattr(clock, "now", frozen)
    return frozen


@pytest.fixture
def target():
    server = TargetServer().start()
    yield server
    server.stop()


@pytest.fixture
def live_server():
    """Run the app with uvicorn on a free port. Yields the base URL."""
    from pyscrap.app import app

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("the live server did not start")
        time.sleep(0.01)
    yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    server.should_exit = True
    thread.join(timeout=30)
    sock.close()


@pytest.fixture
def database():
    """A migrated Database in the tmp data dir."""
    settings().data_dir.mkdir(parents=True, exist_ok=True)
    path = settings().db_path
    migrate(path)
    database = Database(path)
    yield database
    database.close()


@pytest.fixture
def app_client():
    """A test client of a new app with its lifespan. The app database is app.state.db."""
    with TestClient(create_app()) as client:
        yield client
