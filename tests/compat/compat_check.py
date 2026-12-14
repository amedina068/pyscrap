"""Send a request to the live server and compare the response with a golden."""

import json
import re

import httpx

KNOWN = {"status", "headers", "json", "text", "text_contains", "message_regex", "length"}
KNOWN |= {"max_seconds"}
KNOWN |= {"requested", "not_requested", "forwarded", "not_forwarded"}


def expand(value, subs: dict[str, str]):
    """Replace the {name} placeholders in the strings of a JSON value."""
    if isinstance(value, str):
        for name, sub in subs.items():
            value = value.replace("{" + name + "}", sub)
        return value
    if isinstance(value, dict):
        return {k: expand(v, subs) for k, v in value.items()}
    return value


def scrape(base: str, request: dict) -> httpx.Response:
    """Send a request dict with params, and optional headers and path."""
    query = {k: json.dumps(v) if isinstance(v, dict) else v for k, v in request["params"].items()}
    url = base + request.get("path", "/api/v1/")
    return httpx.get(url, params=query, headers=request.get("headers"), timeout=60)


def check(response: httpx.Response, expect: dict, target) -> None:
    assert set(expect) <= KNOWN, f"unknown expect keys: {sorted(set(expect) - KNOWN)}"
    assert response.status_code == expect["status"], response.text[:300]
    for name, value in expect.get("headers", {}).items():
        assert response.headers.get(name) == value, name
    if "json" in expect:
        assert response.json() == expect["json"]
    if "text" in expect:
        assert response.text == expect["text"]
    if "text_contains" in expect:
        assert expect["text_contains"] in response.text
    if "message_regex" in expect:
        assert re.fullmatch(expect["message_regex"], response.json()["message"])
    if "max_seconds" in expect:
        assert response.elapsed.total_seconds() <= expect["max_seconds"], response.elapsed
    if "length" in expect:
        assert len(response.content) == expect["length"]
    paths = [request["path"] for request in target.requests]
    for path in expect.get("requested", []):
        assert path in paths, path
    for path in expect.get("not_requested", []):
        assert path not in paths, path
    if "forwarded" in expect or "not_forwarded" in expect:
        sent = {k.lower(): v for k, v in target.requests[-1]["headers"].items()}
        for name, value in expect.get("forwarded", {}).items():
            assert sent.get(name) == value, name
        for name in expect.get("not_forwarded", []):
            assert name not in sent, name
