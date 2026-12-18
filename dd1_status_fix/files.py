"""Checked file operations shared by installation and rollback."""

import hashlib
import os
import stat
import tempfile
from pathlib import Path


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_regular(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    check(stat.S_ISREG(mode), f"Refusing symlink or non-regular file: {path}")
    return True


def hash_file(path: Path) -> str | None:
    if not is_regular(path):
        return None
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_verified(path: Path, expected: str) -> bytes:
    check(is_regular(path), f"Missing file: {path}")
    data = path.read_bytes()
    check(digest(data) == expected, f"SHA-256 mismatch: {path}")
    return data


def _sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_atomic(path: Path, data: bytes, expected: str | None = None, mode: int = 0o600) -> None:
    """Stage beside the target. A missing expected digest requires an absent target."""
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".dd1status.")
    staged = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            os.fchmod(fd, mode)
            stream.flush()
            os.fsync(fd)
        check(hash_file(staged) == digest(data), f"Staged data failed verification: {path}")
        check(hash_file(path) == expected, f"File changed during install: {path}")
        os.replace(staged, path)
        _sync_directory(path.parent)
    finally:
        staged.unlink(missing_ok=True)


def remove_verified(path: Path, expected: str) -> None:
    check(hash_file(path) == expected, f"File changed before removal: {path}")
    path.unlink()
    _sync_directory(path.parent)
