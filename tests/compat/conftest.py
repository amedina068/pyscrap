"""Fixtures for the compat suite."""

import asyncio
import socket

import pytest
from playwright.async_api import async_playwright

from pyscrap.config import Settings, settings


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
    """Skip the browser tests when Chromium or Camoufox is missing.

    It runs after the -m deselection, so it probes only for selected browser tests.
    """
    browser_items = [item for item in items if "browser" in item.keywords]
    if not browser_items:
        return
    checks = {"Chromium": _chromium_launches(), "Camoufox": _camoufox_installed()}
    missing = [name for name, ok in checks.items() if not ok]
    if missing:
        skip = pytest.mark.skip(reason=f"browser not found: {', '.join(missing)}")
        for item in browser_items:
            item.add_marker(skip)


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
