"""Golden checks of the API contract with raw HTTP calls. Browser cases need Chromium."""

import json
from pathlib import Path

import pytest

from pyscrap.config import settings

from .compat_check import check, expand, scrape

GOLDEN = json.loads((Path(__file__).parent / "golden" / "responses.json").read_text())
CASES = [
    pytest.param(name, id=name, marks=[pytest.mark.browser] if case.get("browser") else [])
    for name, case in sorted(GOLDEN.items())
]


@pytest.mark.parametrize("name", CASES)
def test_golden(name, live_server, target, api_key, closed_url, monkeypatch):
    case = expand(GOLDEN[name], {"target": target.url, "closed": closed_url, "api_key": api_key})
    for var, value in case.get("env", {}).items():
        monkeypatch.setenv(var, value)
    settings.cache_clear()
    if case.get("warm"):
        scrape(live_server, {"params": {"api_key": api_key, "url": target.url + "/html"}})
    check(scrape(live_server, case["request"]), case["expect"], target)
