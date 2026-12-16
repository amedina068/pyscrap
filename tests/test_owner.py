import base64
import json
import stat

import pytest
import uvicorn
from fixtures.cli import run

from pyscrap import cli, db, owner
from pyscrap.config import settings


def file_token() -> str:
    return json.loads(owner.token_path(settings().data_dir).read_text())["token"]


def add_owner() -> None:
    conn = db.connect(settings().db_path)
    owner.create(conn, "unused")
    conn.close()


def test_serve_prints_the_setup_url_last_while_no_owner_exists(monkeypatch, capsys):
    async def main_loop(server):
        pass

    monkeypatch.setattr(uvicorn.Server, "main_loop", main_loop)
    monkeypatch.setenv("PYSCRAP_HOST", "0.0.0.0")
    monkeypatch.setenv("PYSCRAP_PORT", "0")
    assert cli.main([]) == 0
    token = file_token()
    assert stat.S_IMODE(owner.token_path(settings().data_dir).stat().st_mode) == 0o600
    # The seam stops the server at once, so the shutdown lines follow the startup lines.
    lines = capsys.readouterr().err.splitlines()
    ready = next(i for i, line in enumerate(lines) if line.startswith("✓"))
    url = f"http://localhost:0/setup?token={token}"
    assert lines[ready + 1] == f"→ Open {url} (valid for 1 hour, until you set a password)"
    assert [line for line in lines if token in line] == [lines[ready + 1]]

    add_owner()
    assert cli.main([]) == 0
    assert "→ Open" not in capsys.readouterr().err


def test_a_failed_token_write_at_startup_exits_1(monkeypatch, capsys):
    def denied(data_dir):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(owner, "new_token", denied)
    monkeypatch.setenv("PYSCRAP_PORT", "0")
    assert cli.main([]) == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "✗ pyscrap cannot write the setup token" in err


def test_setup_url_and_install_write_a_new_token(capsys):
    code, out = run(capsys, "setup-url")
    assert code == 0
    assert out["data"]["setup_url"] == f"http://127.0.0.1:8080/setup?token={file_token()}"
    code, out = run(capsys, "install")
    assert (code, out["data"]["status"]) == (0, "needs_setup")
    assert out["data"]["setup_url"].endswith(file_token())

    add_owner()
    assert run(capsys, "install")[1]["data"] == {"status": "exists"}
    code, out = run(capsys, "setup-url")
    assert code == 3
    assert out["errors"][0]["code"] == "owner_exists"


@pytest.mark.real_scrypt
def test_the_hash_is_scrypt_with_a_16_byte_salt_and_verifies():
    stored = owner.hash_password("twelve chars")
    name, n, r, p, salt, _ = stored.split("$")
    assert (name, n, r, p, len(base64.b64decode(salt))) == ("scrypt", "131072", "8", "1", 16)
    assert stored != owner.hash_password("twelve chars")
    assert owner.verify_password("twelve chars", stored)
    assert not owner.verify_password("twelve chars!", stored)
