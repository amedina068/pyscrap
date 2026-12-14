import json

import pytest

from pyscrap import cli
from pyscrap.config import settings


def run(capsys, *argv):
    code = cli.main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


@pytest.fixture
def no_launch(monkeypatch):
    """Chromium launches at once. Camoufox is not installed."""

    async def launch(config):
        pass

    monkeypatch.setitem(cli.LAUNCHERS, "chromium", (launch, "unused"))
    monkeypatch.setattr(cli, "camoufox_present", lambda: False)


def test_doctor_fails_without_camoufox(database, no_launch, capsys):
    code, out = run(capsys, "doctor")
    assert code == 1 and out["ok"] is False
    assert out["data"]["checks"] == {
        "data_dir": "ok",
        "write_access": "ok",
        "chromium": "ok",
        "camoufox": "fail",
        "database": "ok",
        "clock": "ok",
    }
    [problem] = out["errors"]
    assert problem["code"] == "camoufox" and problem["fix"] == "uv run camoufox fetch"


def test_doctor_fix_creates_the_dir_and_the_secret_key_only(no_launch, capsys):
    data = settings().data_dir
    code, out = run(capsys, "doctor", "--fix")
    assert (data / ".secrets" / "secret_key").exists() and not (data / "pyscrap.db").exists()
    assert out["data"]["checks"]["data_dir"] == "ok"
    assert out["data"]["checks"]["database"] == "fail"


@pytest.mark.browser
def test_doctor_launches_both_browsers(database, capsys):
    code, out = run(capsys, "doctor")
    assert (code, out["errors"]) == (0, [])


def test_status_reads_the_database_without_a_server(database, monkeypatch, capsys):
    monkeypatch.setattr(cli, "chromium_present", lambda config: True)
    monkeypatch.setattr(cli, "camoufox_present", lambda: False)
    code, out = run(capsys, "status")
    assert code == 0 and out["data"]["database_ok"] is True
    assert out["data"]["schema_version"] >= 1 and out["data"]["key_count"] == 0
    assert out["data"]["owner_exists"] is False and out["data"]["proxy_count"] == 0
    assert out["data"]["browsers"] == {"chromium": True, "camoufox": False}


def test_status_without_a_database_fails_and_creates_no_file(monkeypatch, capsys):
    monkeypatch.setattr(cli, "chromium_present", lambda config: False)
    code, out = run(capsys, "status")
    assert code == 1 and out["data"]["database_ok"] is False
    assert not (settings().data_dir / "pyscrap.db").exists()
