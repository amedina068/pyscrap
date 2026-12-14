import json
import os
import signal
import sqlite3
import subprocess
import sys

import pytest

from pyscrap import cli, db
from pyscrap.config import settings


def test_no_subcommand_runs_serve():
    assert cli.parse([]).command == "serve"


@pytest.mark.parametrize("argv", [["nope"], ["status", "--bad"]])
def test_bad_input_exits_2_with_one_json_object(argv, capsys):
    assert cli.main([*argv, "--json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["schema"] == 1 and out["data"] == {}
    assert out["errors"][0]["code"] == "bad_input"


def test_ctrl_c_stops_serve_without_a_traceback(tmp_path):
    env = {**os.environ, "PYSCRAP_PORT": "0", "PYSCRAP_DATA_DIR": str(tmp_path / "data")}
    code = "import sys; from pyscrap.cli import main; sys.exit(main())"
    server = subprocess.Popen(
        [sys.executable, "-c", code], cwd=tmp_path, env=env, stderr=subprocess.PIPE, text=True
    )
    lines = []
    while not lines or not lines[-1].startswith("✓"):
        lines.append(server.stderr.readline())
        assert lines[-1], "serve stopped before it was ready"
    server.send_signal(signal.SIGINT)
    rest = server.communicate(timeout=30)[1]
    assert "Traceback" not in rest and server.returncode == 0


def test_a_read_only_parent_gets_a_fix_for_the_parent(monkeypatch, tmp_path, capsys):
    parent = tmp_path / "ro"
    parent.mkdir(mode=0o500)
    monkeypatch.setenv("PYSCRAP_DATA_DIR", str(parent / "data"))
    assert cli.main(["serve", "--json"]) == 1
    [problem] = json.loads(capsys.readouterr().out)["errors"]
    assert problem["fix"].endswith(f"chown -R {os.getuid()} {parent}")


def test_a_sqlite_error_in_boot_exits_1(monkeypatch, capsys):
    def broken(path):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(db, "migrate", broken)
    assert cli.main(["serve", "--json"]) == 1
    [problem] = json.loads(capsys.readouterr().out)["errors"]
    assert problem == {"code": "boot_failed", "message": "disk I/O error", "fix": ""}


def test_key_create_list_and_revoke(capsys):
    def run(*argv):
        code = cli.main([*argv, "--json"])
        return code, json.loads(capsys.readouterr().out)

    code, created = run("key:create", "--name", "crawler", "--quota", "10")
    key = created["data"]
    assert code == 0 and key["key"].startswith("psk_")
    code, listed = run("key:list")
    assert key["key"] not in json.dumps(listed) and listed["data"]["keys"][0]["monthly_quota"] == 10
    assert run("key:revoke", "99")[0] == 2
    assert run("key:revoke", key["prefix"])[0] == 0
    code, again = run("key:revoke", str(key["id"]))
    assert code == 3 and again["errors"][0]["code"] == "already_revoked"
    assert run("key:create", "--name", "x", "--quota", "0")[0] == 2

    run("key:create", "--name", "a")
    run("key:create", "--name", "b")
    conn = db.connect(settings().data_dir / "pyscrap.db")
    conn.execute("UPDATE api_keys SET prefix = 'psk_same' WHERE revoked_at IS NULL")
    conn.close()
    code, out = run("key:revoke", "psk_same")
    assert code == 2 and out["errors"][0]["code"] == "ambiguous_key"
