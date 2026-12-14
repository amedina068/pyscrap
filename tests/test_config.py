import os
from datetime import UTC, datetime
from pathlib import Path

from pyscrap import clock
from pyscrap.config import Settings


def test_defaults(monkeypatch):
    for name in list(os.environ):
        if name.startswith("PYSCRAP_"):
            monkeypatch.delenv(name)
    s = Settings(_env_file=None)
    assert s.port == 8080
    assert s.chromium_path == ""
    assert s.data_dir == Path("./data")
    assert s.log_retention_days == 14
    assert s.proxy_check_url == "https://api.ipify.org?format=json"


def test_env_overrides_port(monkeypatch):
    monkeypatch.setenv("PYSCRAP_PORT", "8790")
    assert Settings(_env_file=None).port == 8790


def test_now_is_aware_utc():
    now = clock.now()
    assert now.tzinfo is not None
    assert now.utcoffset().total_seconds() == 0


def test_iso_format():
    dt = datetime(2026, 12, 14, 9, 5, 7, 123456, tzinfo=UTC)
    assert clock.iso(dt) == "2026-12-14T09:05:07Z"
