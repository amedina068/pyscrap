import pytest
from fixtures.cli import run

from pyscrap import cli
from pyscrap.config import settings


@pytest.fixture
def no_launch(monkeypatch):
    """Chromium launches at once. Camoufox is not installed."""

    async def launch(config):
        pass

    monkeypatch.setitem(cli.LAUNCHERS, "chromium", (launch, "unused"))
    monkeypatch.setattr(cli, "camoufox_present", lambda: False)


def test_doctor_fails_without_camoufox(database, no_launch, capsys):
    code, out = run(capsys, "doctor")
    assert code == 1
    assert out["ok"] is False
    ok = dict.fromkeys(["data_dir", "write_access", "chromium", "database", "clock"], "ok")
    assert out["data"]["checks"] == {**ok, "camoufox": "fail"}
    [problem] = out["errors"]
    assert problem["code"] == "camoufox"
    assert problem["fix"] == "uv run camoufox fetch"


def test_doctor_fix_creates_the_dir_and_the_secret_key_only(no_launch, capsys):
    data = settings().data_dir
    _code, out = run(capsys, "doctor", "--fix")
    assert (data / ".secrets" / "secret_key").exists()
    assert not (data / "pyscrap.db").exists()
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
    assert code == 0
    assert out["data"]["database_ok"] is True
    assert out["data"]["schema_version"] >= 1
    assert out["data"]["key_count"] == 0
    assert out["data"]["owner_exists"] is False
    assert out["data"]["proxy_count"] == 0
    assert out["data"]["browsers"] == {"chromium": True, "camoufox": False}


def test_status_without_a_database_fails_and_creates_no_file(monkeypatch, capsys):
    monkeypatch.setattr(cli, "chromium_present", lambda config: False)
    code, out = run(capsys, "status")
    assert code == 1
    assert out["data"]["database_ok"] is False
    assert not settings().db_path.exists()
