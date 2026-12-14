"""Send a request to the live server and compare the response with a golden."""

import json
import re

import httpx


def expand(value, subs: dict[str, str]):
    """Replace the {name} placeholders in the strings of a JSON value."""
    if isinstance(value, str):
        for name, sub in subs.items():
            value = value.replace("{" + name + "}", sub)
        return value
    if isinstance(value, dict):
        return {k: expand(v, subs) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, subs) for v in value]
    return value


def scrape(base: str, params: dict, headers: dict | None = None, path: str = "/api/v1/"):
    query = {k: json.dumps(v) if isinstance(v, dict) else v for k, v in params.items()}
    return httpx.get(f"{base}{path}", params=query, headers=headers, timeout=60)


def check(response: httpx.Response, expect: dict, target) -> None:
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
    if "length" in expect:
        assert len(response.content) == expect["length"]
    if "forwarded" in expect or "not_forwarded" in expect:
        sent = {k.lower(): v for k, v in target.requests[-1]["headers"].items()}
        for name, value in expect.get("forwarded", {}).items():
            assert sent.get(name) == value, name
        for name in expect.get("not_forwarded", []):
            assert name not in sent, name
