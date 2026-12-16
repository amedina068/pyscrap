"""Checks of the settings errors, the CLI help, and the developer and install docs."""

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from pyscrap import cli
from pyscrap.config import Settings

FIX = "See the Settings table in README.md."
ROOT = Path(__file__).resolve().parent.parent


def repo_text(name: str) -> str:
    """A repo file. The image test target copies only tests/, so skip there."""
    path = ROOT / name
    if not path.exists():
        pytest.skip(f"{name} is not in this tree")
    return path.read_text()


@pytest.mark.parametrize(
    ("name", "value", "text"),
    [
        ("PYSCRAP_PORT", "abc", "valid integer"),
        ("PYSCRAP_API_KEYS", "abc", "JSON list"),
        ("PYSCRAP_BROWSER_CONCURRENCY", "0", "greater than or equal to 1"),
    ],
)
def test_a_bad_setting_exits_2_with_the_variable_name_and_no_traceback(
    monkeypatch, capsys, name, value, text
):
    monkeypatch.setenv(name, value)
    assert cli.main(["status", "--json"]) == 2
    out = capsys.readouterr()
    [problem] = json.loads(out.out)["errors"]
    assert problem["code"] == "bad_setting"
    assert problem["message"].startswith(f"{name}: ")
    assert text in problem["message"]
    assert problem["fix"] == FIX
    assert "Traceback" not in out.err
    assert f"✗ {name}: " in out.err


def test_a_bad_api_keys_value_is_not_printed(monkeypatch, capsys):
    monkeypatch.setenv("PYSCRAP_API_KEYS", "psk_not-json-secret")
    assert cli.main(["status"]) == 2
    out = capsys.readouterr()
    assert "psk_not-json-secret" not in out.out + out.err


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PYSCRAP_BROWSER_CONCURRENCY", "0"),
        ("PYSCRAP_STEALTH_CONCURRENCY", "-1"),
        ("PYSCRAP_HTTP_CONCURRENCY", "0"),
        ("PYSCRAP_PORT", "99999"),
        ("PYSCRAP_PORT", "-1"),
        ("PYSCRAP_LOG_RETENTION_DAYS", "0"),
        ("PYSCRAP_PER_HOST_INTERVAL", "-0.5"),
        ("PYSCRAP_TIMEOUT", "0"),
    ],
)
def test_settings_refuse_values_that_hang_or_break_the_server(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_keep_the_values_that_the_tests_and_the_docs_use(monkeypatch):
    # Port 0 lets the OS pick a free port. The tests start serve with it.
    # The compat suite uses a timeout below 1 s.
    values = [("PYSCRAP_PORT", "0"), ("PYSCRAP_PER_HOST_INTERVAL", "0"), ("PYSCRAP_TIMEOUT", "0.5")]
    for name, value in values:
        monkeypatch.setenv(name, value)
    config = Settings(_env_file=None)
    assert (config.port, config.per_host_interval, config.timeout) == (0, 0, 0.5)


def test_a_missing_data_dir_gets_a_fix_that_does_not_chown_the_parent(monkeypatch, tmp_path):
    parent = tmp_path / "ro"
    parent.mkdir(mode=0o500)
    data_dir = parent / "data"
    try:
        problem = cli.write_problem(data_dir)
    finally:
        parent.chmod(0o700)
    assert "-R" not in problem["fix"]
    assert f"chown {os.getuid()} {parent}" not in problem["fix"]
    assert problem["fix"].endswith(f"sudo install -d -m 700 -o {os.getuid()} {data_dir}")


def test_an_existing_data_dir_keeps_the_recursive_chown(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o500)
    try:
        problem = cli.write_problem(data_dir)
    finally:
        data_dir.chmod(0o700)
    assert problem["fix"].endswith(f"sudo chown -R {os.getuid()} {data_dir}")


def help_text(capsys, *argv: str) -> str:
    with pytest.raises(SystemExit):
        cli.main([*argv, "--help"])
    return " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize(
    ("command", "does"),
    [("serve", "run the API server"), ("doctor", "check this install")],
)
def test_command_help_says_what_it_does_and_where_the_settings_come_from(capsys, command, does):
    text = help_text(capsys, command)
    assert does in text
    assert "Settings come from PYSCRAP_* environment variables. See README.md, Settings." in text


def test_top_level_help_lists_the_exit_codes(capsys):
    text = help_text(capsys)
    assert "Exit codes: 0 success, 1 failed, 2 bad input, 3 conflict." in text


def test_the_gate_runs_pytest_in_parallel_and_audits_the_runtime_npm_packages():
    gate = repo_text("scripts/ci-local.sh")
    assert 'uv run pytest -q -m "not browser" -n auto' in gate
    assert "npm audit --omit=dev" in gate
    dev = tomllib.loads(repo_text("pyproject.toml"))["dependency-groups"]["dev"]
    assert any(name.startswith("pytest-xdist") for name in dev)


def test_the_gate_runs_mypy_and_checks_the_branch_coverage():
    gate = repo_text("scripts/ci-local.sh")
    assert "\nuv run mypy\n" in gate
    assert re.search(r"pytest .*--cov --cov-report=\S+ --cov-fail-under=\d+\n", gate)
    project = tomllib.loads(repo_text("pyproject.toml"))
    dev = project["dependency-groups"]["dev"]
    assert {name.split(">")[0] for name in dev} >= {"mypy", "pytest-cov"}
    assert project["tool"]["coverage"]["run"]["branch"] is True


def test_contributing_gives_the_fast_loop_the_secret_scan_and_the_dev_proxy_setting():
    text = repo_text("CONTRIBUTING.md")
    fast = text.split("## Fast loop", 1)[1].split("\n## ", 1)[0]
    assert "uv run ruff check" in fast
    assert '-m "not browser" -n auto' in fast
    assert "scripts/gitleaks.sh history" in text
    assert "PYSCRAP_API" in text
    assert "PYSCRAP_API" in repo_text("web/vite.config.ts")


def test_the_dockerfile_pins_the_camoufox_build_that_the_locked_package_pairs_with():
    from camoufox.browser_pin import load_pin

    text = repo_text("Dockerfile")
    assert f"ARG CAMOUFOX_BUILD={load_pin().spec}\n" in text
    assert re.search(r"ARG CAMOUFOX_SHA256=[0-9a-f]{64}\n", text)
    assert '"sha256\\":\\"$CAMOUFOX_SHA256' in text


def test_each_dependabot_entry_waits_7_days():
    text = repo_text(".github/dependabot.yml")
    assert text.count("cooldown: {default-days: 7}") == text.count("package-ecosystem:") == 4


LIMITS = ["--memory 3g", "--pids-limit 1024", "--tmpfs /tmp:size=512m"]


@pytest.mark.parametrize("name", ["docker-compose.yml", "docker-compose.image.yml"])
def test_compose_limits_memory_processes_and_tmp(name):
    text = repo_text(name)
    assert "mem_limit: 3g" in text
    assert "pids_limit: 1024" in text
    assert "- /tmp:size=512m" in text


def test_every_docker_run_of_the_docs_and_install_restarts_and_limits_the_container():
    dry_run = subprocess.run(
        [ROOT / "install.sh", "--dry-run", "--non-interactive"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    runs = [line for line in dry_run.splitlines() if "docker run -d" in line]
    for doc in ["README.md", "INSTALL.md"]:
        runs += [line for line in repo_text(doc).splitlines() if "docker run -d" in line]
    assert len(runs) == 4
    for line in runs:
        assert "--restart unless-stopped" in line, line
        assert all(limit in line for limit in LIMITS), line


def test_the_readme_gives_compose_a_pinned_upgrade_and_a_rollback():
    readme = repo_text("README.md")
    assert "docker-compose.image.yml" in readme
    assert "install.sh" in readme
    upgrade = readme.split("## Upgrade", 1)[1].split("\n## ", 1)[0]
    assert "ghcr.io/amedina068/pyscrap:0.1.0" in upgrade
    assert "To roll back" in upgrade
    # The publish workflow pushes the version tag that the rollback uses.
    publish = repo_text(".github/workflows/docker-publish.yml")
    assert "${{ env.IMAGE }}:${{ steps.version.outputs.version }}\n" in publish
    assert "does not go through the filter, so this byte cap does not apply" in readme
