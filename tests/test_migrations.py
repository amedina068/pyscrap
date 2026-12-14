import sqlite3
import subprocess
import sys
import time

import pytest

from pyscrap import db

RACE = """
import sys, time
from pathlib import Path
from pyscrap import db
go = Path(sys.argv[1])
while not go.exists():
    time.sleep(0.001)
db.migrate(Path(sys.argv[2]), Path(sys.argv[3]))
"""


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "001_first.sql").write_text(
        "CREATE TABLE a (x INTEGER);\n" + "".join(f"CREATE TABLE a{n} (x);\n" for n in range(50))
    )
    return folder


def tables(path):
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall()
    return {name for (name,) in rows}


def user_version(path):
    with sqlite3.connect(path) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def test_migrate_applies_new_files_once(tmp_path, folder):
    path = tmp_path / "pyscrap.db"
    assert db.migrate(path, folder) == 1
    assert db.migrate(path, folder) == 1
    assert "a" in tables(path)


def test_failed_file_leaves_no_partial_table(tmp_path, folder):
    path = tmp_path / "pyscrap.db"
    (folder / "002_broken.sql").write_text("CREATE TABLE partial (x);\nSELECT * FROM missing;\n")
    with pytest.raises(sqlite3.OperationalError):
        db.migrate(path, folder)
    assert "partial" not in tables(path)
    assert user_version(path) == 1


def test_two_processes_migrate_at_once(tmp_path, folder):
    path, go = tmp_path / "pyscrap.db", tmp_path / "go"
    args = [sys.executable, "-c", RACE, str(go), str(path), str(folder)]
    procs = [subprocess.Popen(args, stderr=subprocess.PIPE, text=True) for _ in range(2)]
    time.sleep(0.5)
    go.touch()
    results = [(proc.wait(30), proc.stderr.read()) for proc in procs]
    assert results == [(0, ""), (0, "")]
    assert user_version(path) == 1


def test_newer_schema_refuses_to_start(tmp_path, folder):
    path = tmp_path / "pyscrap.db"
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA user_version = 99")
    with pytest.raises(db.SchemaTooNewError, match="version 99"):
        db.migrate(path, folder)


SCHEMA = {
    "owner": "id password_hash created_at",
    "settings": "name value",
    "api_keys": "id name prefix hash monthly_quota max_concurrency created_at revoked_at last_used_at",
    "key_usage": "key_id month count",
    "proxies": "id label url_encrypted display country premium enabled last_check_at"
    " last_check_ok last_check_error last_exit_ip created_at",
    "request_log": "id created_at key_id key_label host url render_js transport proxy_id"
    " status kind duration_ms bytes error",
}


def test_init_migration_creates_the_schema(tmp_path):
    path = tmp_path / "pyscrap.db"
    assert db.migrate(path) == 1
    with sqlite3.connect(path) as conn:
        for table, columns in SCHEMA.items():
            found = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            assert found == columns.split(), table
        # AUTOINCREMENT: a deleted proxy id is never given to a new proxy.
        assert conn.execute(
            "SELECT name FROM sqlite_schema WHERE name = 'sqlite_sequence'"
        ).fetchone()
