"""The secret key in $DATA/.secrets and the keys that HKDF derives from it.

This module is not named secrets.py, so it does not hide the stdlib secrets module.
"""

import base64
import os
import stat
from contextlib import suppress
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_BYTES = 32


class KeyFileError(RuntimeError):
    pass


def load_secret_key(data_dir: Path) -> bytes:
    """Return the secret key. The first call creates $DATA/.secrets (700) and the key (600).

    A folder or a key file with other permissions raises KeyFileError with the chmod fix.
    """
    folder = data_dir / ".secrets"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_mode(folder, 0o700)
    path = folder / "secret_key"
    if not path.exists():
        _create(path)
    _check_mode(path, 0o600)
    key = path.read_bytes()
    if len(key) != KEY_BYTES:
        raise KeyFileError(f"{path} does not hold {KEY_BYTES} bytes. Restore it from a backup.")
    return key


def _check_mode(path: Path, want: int) -> None:
    if (have := stat.S_IMODE(path.stat().st_mode)) != want:
        raise KeyFileError(
            f"{path} must have mode {want:o}, not {have:o}. Run: chmod {want:o} {path}"
        )


def _create(path: Path) -> None:
    # Write the full key to a temp file (O_EXCL, 600), then link it to the final name.
    # The link fails when the name exists, so all racing processes read the first key.
    tmp = path.with_name(f".secret_key.{os.getpid()}")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(os.urandom(KEY_BYTES))
            file.flush()
            os.fsync(file.fileno())
        with suppress(FileExistsError):
            os.link(tmp, path)
    finally:
        tmp.unlink()


def _derive(key: bytes, label: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=label.encode()).derive(key)


def fernet_key(key: bytes) -> bytes:
    """The Fernet key that encrypts the proxy URLs."""
    return base64.urlsafe_b64encode(_derive(key, "pyscrap-fernet-v1"))


def session_key(key: bytes) -> bytes:
    """The key that signs the admin session cookie."""
    return _derive(key, "pyscrap-session-v1")
