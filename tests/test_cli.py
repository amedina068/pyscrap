import errno
import json
import os
import signal
import socket
import sqlite3
import stat
import subprocess
import sys

import httpx
import pytest
from fixtures.cli import run

from pyscrap import cli, db, keyfile, owner
from pyscrap.config import Settings, settings


def test_no_subcommand_runs_serve():
    assert cli.parse([]).command == "serve"


@pytest.mark.parametrize("argv", [["nope"], ["status", "--bad"]])
def test_bad_input_exits_2_with_one_json_object(argv, capsys):
    assert cli.main([*argv, "--json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["schema"] == 1 and out["data"] == {}
    assert out["errors"][0]["code"] == "bad_input"


def start_serve(tmp_path, port: int = 0) -> subprocess.Popen:
    """Start serve in a new process. Return when the ready line prints."""
    env = {**os.environ, "PYSCRAP_PORT": str(port), "PYSCRAP_DATA_DIR": str(tmp_path / "data")}
    env.pop("FORWARDED_ALLOW_IPS", None)
    code = "import sys; from pyscrap.cli import main; sys.exit(main())"
    server = subprocess.Popen(
        [sys.executable, "-c", code], cwd=tmp_path, env=env, stderr=subprocess.PIPE, text=True
    )
    lines = []
    while not lines or not lines[-1].startswith("✓"):
        lines.append(server.stderr.readline())
        assert lines[-1], "serve stopped before it was ready"
    return server


def test_ctrl_c_stops_serve_without_a_traceback(tmp_path):
    server = start_serve(tmp_path)
    server.send_signal(signal.SIGINT)
    rest = server.communicate(timeout=30)[1]
    assert "Traceback" not in rest and server.returncode == 0


def test_serve_trusts_no_forwarded_header_by_default(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = start_serve(tmp_path, port)
    base = f"http://127.0.0.1:{port}"
    try:
        codes = [
            httpx.post(
                f"{base}/admin/api/login",
                json={"password": "wrong-password"},
                headers={"origin": base, "x-forwarded-for": f"203.0.113.{n}"},
            ).status_code
            for n in range(6)
        ]
    finally:
        server.send_signal(signal.SIGINT)
        server.communicate(timeout=30)
    assert codes == [401] * 5 + [429]


def test_serve_passes_forwarded_allow_ips_from_dot_env_and_the_env_wins(monkeypatch, tmp_path):
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("FORWARDED_ALLOW_IPS=127.0.0.1\n")
    monkeypatch.setitem(Settings.model_config, "env_file", ".env")
    seen = []
    monkeypatch.setattr(cli._ReadyServer, "run", lambda self: seen.append(self.config))
    assert cli.main(["serve"]) == 0
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "192.0.2.1")
    settings.cache_clear()
    assert cli.main(["serve"]) == 0
    assert [config.forwarded_allow_ips for config in seen] == ["127.0.0.1", "192.0.2.1"]


def test_a_read_only_parent_gets_a_fix_for_the_parent(monkeypatch, tmp_path, capsys):
    parent = tmp_path / "ro"
    parent.mkdir(mode=0o500)
    monkeypatch.setenv("PYSCRAP_DATA_DIR", str(parent / "data"))
    assert cli.main(["serve", "--json"]) == 1
    [problem] = json.loads(capsys.readouterr().out)["errors"]
    assert problem["fix"].endswith(f"chown -R {os.getuid()} {parent}")


def test_a_read_only_file_system_gets_the_mount_fix(monkeypatch, tmp_path):
    def read_only(**kwargs):
        raise OSError(errno.EROFS, "Read-only file system")

    monkeypatch.setattr(cli.tempfile, "TemporaryFile", read_only)
    problem = cli.write_problem(tmp_path)
    assert problem["message"] == f"pyscrap cannot write to {tmp_path}: Read-only file system."
    assert problem["fix"] == f"Mount {tmp_path} read-write."


def test_a_sqlite_error_in_boot_exits_1(monkeypatch, capsys):
    def broken(path):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(db, "migrate", broken)
    assert cli.main(["serve", "--json"]) == 1
    [problem] = json.loads(capsys.readouterr().out)["errors"]
    assert problem == {"code": "boot_failed", "message": "disk I/O error", "fix": ""}


def test_key_create_list_and_revoke(capsys):
    code, created = run(capsys, "key:create", "--name", "crawler", "--quota", "10")
    key = created["data"]
    assert code == 0 and key["key"].startswith("psk_")
    code, listed = run(capsys, "key:list")
    assert key["key"] not in json.dumps(listed) and listed["data"]["keys"][0]["monthly_quota"] == 10
    assert run(capsys, "key:revoke", "99")[0] == 2
    assert run(capsys, "key:revoke", key["prefix"])[0] == 0
    code, again = run(capsys, "key:revoke", str(key["id"]))
    assert code == 3 and again["errors"][0]["code"] == "already_revoked"
    assert run(capsys, "key:create", "--name", "x", "--quota", "0")[0] == 2

    run(capsys, "key:create", "--name", "a")
    run(capsys, "key:create", "--name", "b")
    conn = db.connect(settings().db_path)
    conn.execute("UPDATE api_keys SET prefix = 'psk_same' WHERE revoked_at IS NULL")
    conn.close()
    code, out = run(capsys, "key:revoke", "psk_same")
    assert code == 2 and out["errors"][0]["code"] == "ambiguous_key"


def test_an_os_error_from_the_secret_key_exits_1_with_a_fix(monkeypatch, capsys):
    def denied(data_dir):
        raise PermissionError(13, "Permission denied", str(data_dir / ".secrets"))

    monkeypatch.setattr(keyfile, "load_secret_key", denied)
    assert cli.main(["serve", "--json"]) == 1
    [problem] = json.loads(capsys.readouterr().out)["errors"]
    assert problem["code"] == "boot_failed" and "Permission denied" in problem["message"]
    assert problem["fix"].endswith(f"chown -R {os.getuid()} {settings().data_dir}")


def test_a_failed_chromium_path_launch_names_the_path(monkeypatch):
    async def fail(config):
        raise RuntimeError("Executable doesn't exist")

    monkeypatch.setitem(cli.LAUNCHERS, "chromium", (fail, "uv run playwright install chromium"))
    monkeypatch.setenv("PYSCRAP_CHROMIUM_PATH", "/opt/none/chromium")
    fix = cli.launch_problem("chromium", settings())["fix"]
    assert "PYSCRAP_CHROMIUM_PATH=/opt/none/chromium" in fix


def test_an_unknown_key_message_shows_8_chars_of_the_ref(capsys):
    ref = "psk_" + "a1" * 20
    code, out = run(capsys, "key:revoke", ref)
    assert code == 2 and ref not in out["errors"][0]["message"] + capsys.readouterr().err
    assert ref[:8] in out["errors"][0]["message"]


def test_a_new_data_dir_has_mode_700(capsys):
    assert run(capsys, "key:list")[0] == 0
    assert stat.S_IMODE(settings().data_dir.stat().st_mode) == 0o700


def test_owner_reset_ends_the_sessions_and_prints_a_setup_url(app_client, capsys):
    origin = {"origin": "http://testserver"}
    body = {"token": owner.new_token(settings().data_dir), "password": "twelve chars"}
    assert app_client.post("/admin/api/setup", json=body, headers=origin).status_code == 204
    code, out = run(capsys, "owner:reset")
    assert code == 0 and out["data"]["setup_url"].startswith("http://127.0.0.1:8080/setup?token=")
    assert app_client.post("/admin/api/logout", headers=origin).status_code == 401
    assert app_client.get("/admin/api/setup/status").json() == {"needs_setup": True}


@pytest.mark.parametrize(
    ("host", "env_keys", "warned"),
    [
        ("0.0.0.0", '["tiny-k3y", "' + "k" * 24 + '"]', True),
        ("127.0.0.1", '["tiny-k3y"]', False),
        ("0.0.0.0", '["' + "k" * 24 + '"]', False),
    ],
)
def test_serve_warns_about_a_short_env_key_on_a_public_bind(
    monkeypatch, capsys, host, env_keys, warned
):
    monkeypatch.setenv("PYSCRAP_HOST", host)
    monkeypatch.setenv("PYSCRAP_API_KEYS", env_keys)
    monkeypatch.setattr(cli._ReadyServer, "run", lambda self: None)
    assert cli.main(["serve"]) == 0
    err = capsys.readouterr().err
    assert ("env:1" in err) is warned and "tiny-k3y" not in err and "env:2" not in err


@pytest.mark.parametrize(
    "name", ["playground", "env:1", "", "   ", "x" * 101, "Playground", "a\nb"]
)
def test_key_create_refuses_the_names_that_the_admin_api_refuses(capsys, name):
    code, out = run(capsys, "key:create", "--name", name)
    assert code == 2 and out["errors"][0]["code"] == "bad_input"
    assert run(capsys, "key:list")[1]["data"]["keys"] == []


@pytest.mark.parametrize("flag", ["--quota", "--concurrency"])
def test_key_create_refuses_a_too_large_limit_without_a_traceback(capsys, flag):
    huge = "99999999999999999999999"
    code, out = run(capsys, "key:create", "--name", "x", flag, huge)
    assert (code, out["ok"], out["errors"][0]["code"]) == (2, False, "bad_input")
    assert cli.main(["key:create", "--name", "x", flag, huge]) == 2
    assert "Traceback" not in capsys.readouterr().err
    assert run(capsys, "key:list")[1]["data"]["keys"] == []


def test_key_list_prints_one_line_for_each_key(capsys):
    run(capsys, "key:create", "--name", "a")
    conn = db.connect(settings().db_path)
    conn.execute("UPDATE api_keys SET name = ?", ("x\n99 psk_FAKE admin\u202e",))
    conn.close()
    assert cli.main(["key:list"]) == 0
    [line] = capsys.readouterr().out.splitlines()
    assert line.endswith(" x\\u000a99 psk_FAKE admin\\u202e revoked=no")
