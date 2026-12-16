import stat

import pytest
from cryptography.fernet import Fernet
from fixtures.race import race

from pyscrap import keyfile


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_first_load_creates_a_private_key(tmp_path):
    key = keyfile.load_secret_key(tmp_path / "data")
    folder = tmp_path / "data" / ".secrets"
    assert len(key) == 32
    assert mode(folder) == 0o700
    assert mode(folder / "secret_key") == 0o600
    assert keyfile.load_secret_key(tmp_path / "data") == key


@pytest.mark.parametrize(("name", "bad", "fix"), [("secret_key", 0o644, 600), ("", 0o755, 700)])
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
    data = tmp_path / "data"
    code = f"from pyscrap import keyfile\nprint(keyfile.load_secret_key(Path({str(data)!r})).hex())"
    results = race(tmp_path, code, count=8)
    assert {(status, err) for status, _, err in results} == {(0, "")}
    assert len({out for _, out, _ in results}) == 1
    assert [p.name for p in (data / ".secrets").iterdir()] == ["secret_key"]
