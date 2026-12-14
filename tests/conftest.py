"""Shared fixtures for the tests."""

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

from pyscrap import clock, cloudflare, fetch
from pyscrap.app import create_app
from pyscrap.config import Settings, settings
from pyscrap.db import Database, migrate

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
    path = settings().data_dir / "pyscrap.db"
    migrate(path)
    database = Database(path)
    yield database
    database.close()


@pytest.fixture
def app_client():
    """A test client of a new app with its lifespan. The app database is app.state.db."""
    with TestClient(create_app()) as client:
        yield client
