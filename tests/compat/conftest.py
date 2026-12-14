"""Fixtures for the compat suite."""

import socket

import pytest

from pyscrap.config import settings


@pytest.fixture(autouse=True)
def no_host_interval(isolated, monkeypatch):
    """Every compat request goes to 127.0.0.1, so remove the wait between two requests."""
    monkeypatch.setenv("PYSCRAP_PER_HOST_INTERVAL", "0")
    settings.cache_clear()


@pytest.fixture
def api_key() -> str:
    return settings().api_keys[0]


@pytest.fixture
def closed_url() -> str:
    """The base URL of a local port with no server."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}"
