"""Golden checks of the API contract with raw HTTP calls and no browser."""

import json
from pathlib import Path

import pytest

from pyscrap.config import settings

from .compat_check import check, expand, scrape

GOLDEN = json.loads((Path(__file__).parent / "golden" / "responses.json").read_text())


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_golden(name, live_server, target, api_key, closed_url, monkeypatch):
    case = expand(GOLDEN[name], {"target": target.url, "closed": closed_url, "api_key": api_key})
    for var, value in case.get("env", {}).items():
        monkeypatch.setenv(var, value)
    settings.cache_clear()
    request = case["request"]
    response = scrape(
        live_server, request["params"], request.get("headers"), request.get("path", "/api/v1/")
    )
    check(response, case["expect"], target)
