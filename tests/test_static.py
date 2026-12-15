import logging

import pytest
from fastapi.testclient import TestClient

from pyscrap import static_files
from pyscrap.app import create_app

INDEX = "<!doctype html><title>pyscrap</title>"
CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


@pytest.fixture
def build(tmp_path, monkeypatch):
    """A fake Vite build: index.html and one asset."""
    folder = tmp_path / "static"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text(INDEX)
    (folder / "assets" / "index-abc.js").write_text("console.log(1)")
    monkeypatch.setattr(static_files, "STATIC_DIR", folder)
    return folder


@pytest.fixture
def client(build):
    with TestClient(create_app()) as client:
        yield client


@pytest.mark.parametrize("path", ["/", "/keys", "/log/123"])
def test_app_paths_get_index_html_with_the_shell_headers(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_setup_page_keeps_no_store(client):
    response = client.get("/setup", params={"token": "x"})
    assert response.text == INDEX
    assert response.headers["cache-control"] == "no-store"


def test_assets_are_immutable(client):
    response = client.get("/assets/index-abc.js")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_missing_asset_is_404_and_not_cached(client):
    response = client.get("/assets/nope.js")
    assert response.status_code == 404
    assert "immutable" not in response.headers.get("cache-control", "")


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/admin/api/nope", {"message": "Not Found", "field": ""}),
        ("/admin/api", {"message": "Not Found", "field": ""}),
        ("/api/nope", {"message": "Not Found"}),
    ],
)
def test_api_prefixes_get_a_json_404(client, path, body):
    response = client.get(path)
    assert response.status_code == 404
    assert response.json() == body


@pytest.mark.parametrize(
    ("method", "path"), [("GET", "/robots.txt"), ("GET", "/keys.json"), ("POST", "/keys")]
)
def test_no_fallback_for_a_file_name_or_another_method(client, method, path):
    response = client.request(method, path)
    assert response.status_code == 404
    assert response.text != INDEX


def test_the_routes_still_win(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/admin/api/setup/status").status_code == 200
    # A POST-only route still answers 405 to a GET.
    assert client.get("/admin/api/login").status_code == 405


def test_no_build_skips_the_mount_with_one_hint(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(static_files, "STATIC_DIR", tmp_path / "missing")
    caplog.set_level(logging.INFO, logger="pyscrap")
    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/keys").status_code == 404
    hints = [r.getMessage() for r in caplog.records if "npm run build" in r.getMessage()]
    assert len(hints) == 1
