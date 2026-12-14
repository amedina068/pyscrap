import stat
import subprocess
import sys
import time

import pytest
from cryptography.fernet import Fernet

from pyscrap import keyfile

RACE = """
import sys
from pathlib import Path
from pyscrap import keyfile
go = Path(sys.argv[1])
while not go.exists():  # spin, so that the processes start together
    pass
print(keyfile.load_secret_key(Path(sys.argv[2])).hex())
"""


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_first_load_creates_a_private_key(tmp_path):
    key = keyfile.load_secret_key(tmp_path / "data")
    folder = tmp_path / "data" / ".secrets"
    assert len(key) == 32
    assert mode(folder) == 0o700
    assert mode(folder / "secret_key") == 0o600
    assert keyfile.load_secret_key(tmp_path / "data") == key


@pytest.mark.parametrize("name, bad, fix", [("secret_key", 0o644, 600), ("", 0o755, 700)])
def test_load_refuses_open_permissions(tmp_path, name, bad, fix):
    keyfile.load_secret_key(tmp_path)
    path = tmp_path / ".secrets" / name
    path.chmod(bad)
    with pytest.raises(keyfile.KeyFileError, match=f"chmod {fix} {path}"):
        keyfile.load_secret_key(tmp_path)


def test_the_two_derived_keys_differ(tmp_path):
    key = keyfile.load_secret_key(tmp_path)
    fernet, session = keyfile.fernet_key(key), keyfile.session_key(key)
    assert fernet != session
    assert keyfile.fernet_key(key) == fernet
    assert Fernet(fernet).decrypt(Fernet(fernet).encrypt(b"x")) == b"x"
    assert len(session) == 32


def test_two_processes_read_the_same_key(tmp_path):
    go = tmp_path / "go"
    args = [sys.executable, "-c", RACE, str(go), str(tmp_path / "data")]
    procs = [subprocess.Popen(args, stdout=subprocess.PIPE, text=True) for _ in range(8)]
    time.sleep(0.5)
    go.touch()
    keys = {proc.communicate(timeout=30)[0] for proc in procs}
    assert all(proc.returncode == 0 for proc in procs)
    assert len(keys) == 1
    assert [p.name for p in (tmp_path / "data" / ".secrets").iterdir()] == ["secret_key"]
