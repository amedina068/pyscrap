"""Golden checks with the official ScrapingBee Python client."""

import json
from pathlib import Path

import pytest
from scrapingbee import ScrapingBeeClient

from .compat_check import check, expand

GOLDEN = json.loads((Path(__file__).parent / "golden" / "client.json").read_text())


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_client_golden(name, live_server, target, api_key):
    case = expand(GOLDEN[name], {"target": target.url, "api_key": api_key})
    client = ScrapingBeeClient(api_key=api_key)
    client.HTML_API_URL = f"{live_server}/api/v1/"
    params = dict(case["params"])
    response = client.html_api(params.pop("url"), params=params, headers=case.get("headers"))
    check(response, case["expect"], target)
