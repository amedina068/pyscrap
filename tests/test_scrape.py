from fastapi.testclient import TestClient

from pyscrap.app import create_app
from pyscrap.config import Settings
from pyscrap.params import parse_scrape_params
from pyscrap.scrape import run_scrape


async def test_run_scrape_reads_the_target(target):
    params = parse_scrape_params({"url": f"{target.url}/html", "render_js": "false"})
    response = await run_scrape(params, {"X-Test": "one"})
    assert response.status_code == 200
    assert b"<h1>Hello fixture</h1>" in response.body
    assert target.requests[-1]["headers"]["X-Test"] == "one"


def test_create_app_uses_its_settings_and_hides_the_docs():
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
