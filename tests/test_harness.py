"""Checks for the test harness in conftest.py and tests/fixtures/target.py."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from conftest import TEST_KEY

from pyscrap import clock, cloudflare, fetch
from pyscrap.config import settings

ROOT = Path(__file__).resolve().parent.parent


# The next two tests run in file order. The second one fails if the
# module state of the first one leaks.
def test_state_write():
    fetch._host_ok["example.com"] = False
    cloudflare._stealth_until["example.com"] = 1e12


def test_state_is_reset():
    assert fetch._host_ok == {}
    assert cloudflare._stealth_until == {}


def test_settings_ignore_dotenv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("PYSCRAP_PORT=1234\n")
    settings.cache_clear()
    assert settings().port == 8080


def test_settings_for_tests(tmp_path):
    s = settings()
    assert s.allow_private is True
    assert s.data_dir == tmp_path / "data"


def test_frozen_clock(frozen_clock):
    first = clock.now()
    frozen_clock.advance(seconds=5)
    assert (clock.now() - first).total_seconds() == 5


async def test_target_pages(target):
    page = await fetch.fetch_http(f"{target.url}/redirect", {}, timeout=5)
    assert page.status == 200
    assert page.url == f"{target.url}/html"
    assert "Hello fixture" in page.text

    missing = await fetch.fetch_http(f"{target.url}/status/418", {}, timeout=5)
    assert missing.status == 418

    binary = await fetch.fetch_http(f"{target.url}/binary", {}, timeout=5)
    assert binary.content == bytes(range(256))
    assert binary.text is None

    challenge = await fetch.fetch_http(f"{target.url}/challenge", {}, timeout=5)
    assert cloudflare.is_challenge(challenge)


async def test_target_hold(target):
    held = asyncio.create_task(fetch.fetch_http(f"{target.url}/hold", {}, timeout=5))
    await asyncio.sleep(0.2)
    assert not held.done()
    target.hold.set()
    assert (await held).status == 200


def test_live_server_scrapes_target(live_server, target):
    params = {"api_key": TEST_KEY, "url": f"{target.url}/html", "render_js": "false"}
    response = httpx.get(f"{live_server}/api/v1/", params=params, timeout=10)
    assert response.status_code == 200
    assert response.headers["Spb-resolved-url"] == f"{target.url}/html"
    assert "Hello fixture" in response.text


@pytest.mark.parametrize("required", [False, True])
def test_a_missing_browser_skips_unless_the_browsers_are_required(tmp_path, required):
    env = {**os.environ, "PYSCRAP_CHROMIUM_PATH": str(tmp_path / "no-chromium")}
    if required:
        env["PYSCRAP_REQUIRE_BROWSERS"] = "1"
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-rs",
            "-p",
            "no:cacheprovider",
            "-m",
            "browser",
            "tests/compat/test_compat_api.py",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "browser not found: Chromium" in run.stdout + run.stderr
    assert (run.returncode != 0, "skipped" in run.stdout) == (required, not required), run.stdout
