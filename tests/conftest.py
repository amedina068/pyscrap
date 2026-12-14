"""Shared fixtures. Only the slices S1a and S4 edit this file."""

import asyncio
import json
import os
import socket
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import uvicorn
from fixtures.target import TargetServer
from playwright.async_api import async_playwright

from pyscrap import clock, cloudflare, fetch
from pyscrap.config import Settings, settings

TEST_KEY = "test-key"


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
    monkeypatch.setenv("PYSCRAP_API_KEYS", json.dumps([TEST_KEY]))
    settings.cache_clear()

    fetch._host_ok.clear()
    fetch._host_locks.clear()
    fetch._host_last.clear()
    fetch._http_slots = fetch._browser_slots = None
    fetch._browser_lock = asyncio.Lock()
    cloudflare._clearances.clear()
    cloudflare._stealth_until.clear()
    cloudflare._solve_locks.clear()
    cloudflare._slots = None
    cloudflare._browser_lock = asyncio.Lock()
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


def pytest_collection_modifyitems(config, items):
    """Skip the browser tests when Chromium or Camoufox is missing."""
    browser_items = [item for item in items if "browser" in item.keywords]
    if not browser_items:
        return
    checks = {"Chromium": _chromium_launches(), "Camoufox": _camoufox_installed()}
    missing = [name for name, ok in checks.items() if not ok]
    if missing:
        skip = pytest.mark.skip(reason=f"browser not found: {', '.join(missing)}")
        for item in browser_items:
            item.add_marker(skip)
