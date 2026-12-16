import logging

import pytest
from fastapi.testclient import TestClient

from pyscrap.app import create_app
from pyscrap.config import Settings
from pyscrap.params import _flag, parse_scrape_params


@pytest.mark.parametrize("render_js", ["false", pytest.param("true", marks=pytest.mark.browser)])
def test_a_slow_target_gives_the_timeout_message(target, render_js):
    params = {"api_key": "test-key", "url": f"{target.url}/slow?s=3", "timeout": "1000"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params={**params, "render_js": render_js})
    assert response.status_code == 500
    assert response.json() == {"message": "The target did not answer in 1 s"}


@pytest.mark.parametrize("value", ["", "0", "false", "No", "off"])
def test_one_falsy_set_for_the_denylist_and_flags(value):
    assert parse_scrape_params({"url": "https://example.com/", "screenshot": value})
    assert _flag(value, default=False) is False
    assert _flag(value, default=True) is (value == "")


def test_no_log_record_holds_the_key(target, caplog):
    caplog.set_level(logging.DEBUG)
    secret = "psk_do_not_log_this_value"
    with TestClient(create_app(Settings(api_keys=[secret], _env_file=None))) as client:
        for url in (f"{target.url}/html", "http://127.0.0.1:1/"):
            client.get("/api/v1/", params={"api_key": secret, "url": url, "render_js": "false"})
            client.get(
                "/api/v1/",
                params={"url": url, "render_js": "false"},
                headers={"Authorization": f"Bearer {secret}"},
            )
    # The httpx and httpx2 loggers belong to the test client, not to the server.
    records = [r for r in caplog.records if r.name not in {"httpx", "httpx2"}]
    assert any(r.name == "pyscrap" for r in records)
    assert not [r for r in records if secret in r.getMessage()]


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [("POST", "/api/v1/", 405), ("GET", "/api/v2/", 404), ("GET", "/api/nope", 404)],
)
def test_an_unknown_api_route_or_method_gives_the_pyscrap_error(method, path, status):
    with TestClient(create_app()) as client:
        response = client.request(method, path)
    assert response.status_code == status
    assert response.json() == {"message": "Method Not Allowed" if status == 405 else "Not Found"}
    assert response.headers["spb-cost"] == "0"
    assert response.headers["content-security-policy"] == "sandbox"
    assert response.headers["x-content-type-options"] == "nosniff"
    if status == 405:
        assert response.headers["allow"] == "GET"
