import logging
import re

import pytest
import uvicorn
from fastapi.testclient import TestClient

from pyscrap import cli, cloudflare, db, fetch, requestlog
from pyscrap.app import create_app
from pyscrap.config import settings


def stop_at_once(monkeypatch) -> list:
    """Let serve start and stop at once. Return the uvicorn configs that it used."""
    configs = []

    async def main_loop(server):
        configs.append(server.config)

    monkeypatch.setattr(uvicorn.Server, "main_loop", main_loop)
    return configs


def test_read_only_data_dir_exits_1_with_the_fix(monkeypatch, capsys):
    monkeypatch.setenv("PYSCRAP_PORT", "0")
    stop_at_once(monkeypatch)
    data = settings().data_dir
    data.mkdir(parents=True)
    data.chmod(0o500)
    try:
        assert cli.main(["serve"]) == 1
    finally:
        data.chmod(0o700)
    assert "chown" in capsys.readouterr().err
    assert not (data / "pyscrap.db").exists()


def test_serve_boots_and_prints_ready_last(monkeypatch, capsys):
    monkeypatch.setenv("PYSCRAP_PORT", "0")
    configs = stop_at_once(monkeypatch)
    assert cli.main([]) == 0
    assert (configs[0].timeout_graceful_shutdown, configs[0].access_log) == (15, False)
    assert (settings().data_dir / ".secrets" / "secret_key").exists()
    # The seam stops the server at once, so the shutdown lines follow the startup lines.
    lines = capsys.readouterr().err.splitlines()
    ready = next(i for i, line in enumerate(lines) if line.startswith("✓"))
    assert re.fullmatch(r"✓ pyscrap is ready \(\d+\.\ds\)", lines[ready])
    assert "Uvicorn running on" in lines[ready - 1]


def test_shutdown_closes_the_browsers_then_the_database(monkeypatch):
    calls = []

    async def close_browser():
        calls.append("chromium")

    async def close_camoufox():
        calls.append("camoufox")

    monkeypatch.setattr(fetch, "close_browser", close_browser)
    monkeypatch.setattr(cloudflare, "close", close_camoufox)
    close_db = db.Database.close
    monkeypatch.setattr(db.Database, "close", lambda self: (calls.append("db"), close_db(self)))
    with TestClient(create_app()) as client:
        assert client.app.state.db.path.name == "pyscrap.db"
    assert calls == ["chromium", "camoufox", "db"]


@pytest.mark.parametrize("secret", ["", " at http://u:p@h/?api_key=x"])
def test_a_dead_browser_driver_still_drains_the_log(monkeypatch, caplog, secret):
    calls = []

    async def dead_driver():
        raise RuntimeError(f"the handler is closed{secret}\nCall log: more")

    async def close_camoufox():
        calls.append("camoufox")

    monkeypatch.setattr(fetch, "close_browser", dead_driver)
    monkeypatch.setattr(cloudflare, "close", close_camoufox)
    close_db = db.Database.close
    monkeypatch.setattr(db.Database, "close", lambda self: (calls.append("db"), close_db(self)))
    row = {"key_id": None, "key_label": "env:1", "url": "https://example.com/", "render_js": 1}
    row |= {"transport": "chromium", "proxy_id": None, "status": 200, "kind": "ok"}
    row |= {"duration_ms": 5, "bytes": 10, "error": None}
    with caplog.at_level(logging.ERROR), TestClient(create_app()) as client:
        client.portal.call(requestlog.put, row)
    assert calls == ["camoufox", "db"]
    conn = db.connect(settings().db_path)
    assert conn.execute("SELECT COUNT(*) FROM request_log").fetchone()[0] == 1
    conn.close()
    [record] = [r for r in caplog.records if r.name == "pyscrap"]
    message = record.getMessage()
    assert message.startswith("shutdown: chromium close failed: the handler is closed")
    assert "u:p" not in message
    assert "api_key=x" not in message
    assert record.exc_info is None


async def test_fixtures_share_one_migrated_database(database, app_client):
    version = await database.read(lambda conn: conn.execute("PRAGMA user_version").fetchone()[0])
    assert version >= 1
    assert app_client.app.state.db.path == database.path


def test_every_api_response_has_the_sandbox_headers(app_client):
    for response in (app_client.post("/api/v1/"), app_client.get("/api/nope")):
        assert response.status_code in (404, 405)
        assert response.headers["content-security-policy"] == "sandbox"
        assert response.headers["x-content-type-options"] == "nosniff"
