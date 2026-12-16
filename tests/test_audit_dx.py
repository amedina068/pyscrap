"""Checks of the settings errors, the CLI help, and the developer and install docs."""

import json

import pytest
from pydantic import ValidationError

from pyscrap import cli
from pyscrap.config import Settings

FIX = "See the Settings table in README.md."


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
    assert problem["message"].startswith(f"{name}: ") and text in problem["message"]
    assert problem["fix"] == FIX
    assert "Traceback" not in out.err and f"✗ {name}: " in out.err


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
    for name, value in [("PYSCRAP_PORT", "0"), ("PYSCRAP_PER_HOST_INTERVAL", "0")]:
        monkeypatch.setenv(name, value)
    config = Settings(_env_file=None)
    assert (config.port, config.per_host_interval) == (0, 0)
