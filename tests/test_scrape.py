import pytest
from conftest import TEST_KEY
from fastapi.testclient import TestClient

from pyscrap import static_files
from pyscrap.app import create_app
from pyscrap.config import Settings
from pyscrap.params import parse_scrape_params
from pyscrap.scrape import run_scrape


async def test_run_scrape_reads_the_target(target):
    params = parse_scrape_params({"url": f"{target.url}/html", "render_js": "false"})
    response = (await run_scrape(params, {"X-Test": "one"}, "env:1", database=None)).response
    assert response.status_code == 200
    assert b"<h1>Hello fixture</h1>" in response.body
    assert target.requests[-1]["headers"]["X-Test"] == "one"


def test_create_app_uses_its_settings_and_hides_the_docs(monkeypatch, tmp_path):
    # With a web build, the app fallback answers /docs with index.html.
    monkeypatch.setattr(static_files, "STATIC_DIR", tmp_path / "missing")
    with TestClient(create_app(Settings(api_keys=["k"], _env_file=None))) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404
        response = client.get("/api/v1/", params={"api_key": "k"})
    assert response.json() == {"message": "The url parameter is required"}


def test_bearer_key_passes_and_the_api_key_param_wins():
    bearer = {"Authorization": "Bearer k"}
    with TestClient(create_app(Settings(api_keys=["k"], _env_file=None))) as client:
        response = client.get("/api/v1/", headers=bearer)
        assert response.json() == {"message": "The url parameter is required"}
        assert client.get("/api/v1/", params={"api_key": "x"}, headers=bearer).status_code == 401


@pytest.mark.parametrize(
    "params, status",
    [
        ({"url": "{t}/html"}, 200),
        ({"url": "{t}/html", "extract_rules": '{"t": "h1"}'}, 200),
        ({"url": "{t}/html", "screenshot": "true"}, 400),
        ({"url": "{t}/html", "api_key": "wrong"}, 401),
        ({"url": "http://127.0.0.1:1/"}, 500),
    ],
)
def test_every_response_has_the_sandbox_headers(target, params, status):
    params = {"api_key": "k", "render_js": "false"} | params
    params["url"] = params["url"].replace("{t}", target.url)
    with TestClient(create_app(Settings(api_keys=["k"], _env_file=None))) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == status
    assert response.headers["content-security-policy"] == "sandbox"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_non_ascii_url_gives_an_ascii_resolved_url(target):
    params = {"api_key": TEST_KEY, "url": f"{target.url}/wiki/日本?q=a%20b", "render_js": "false"}
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/", params=params)
    assert response.status_code == 404  # The fixture has no /wiki page.
    resolved = f"{target.url}/wiki/%E6%97%A5%E6%9C%AC?q=a%20b"
    assert response.headers["Spb-resolved-url"] == resolved
