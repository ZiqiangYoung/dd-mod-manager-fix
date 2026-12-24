"""Shared paths, file safeguards and fix contract."""

import fcntl
import hashlib
import os
import stat
import subprocess
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

VERSION = "0.3.0"
COMMAND = "dd-mod-manager-fix"
APP_ID = "262060"

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
BUILD = ROOT / "build"
SHARE = Path.home() / ".local/share"
STEAM = SHARE / "Steam"
GAME = STEAM / "steamapps/common/DarkestDungeon"
PREFIX = STEAM / f"steamapps/compatdata/{APP_ID}/pfx"
STATE = SHARE / COMMAND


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
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{COMMAND}.")
    staged = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            os.fchmod(fd, mode)
            stream.flush()
            os.fsync(fd)
        check(hash_file(staged) == digest(data), f"Staged data failed verification: {path}")
        check(hash_file(path) == expected, f"File changed before replacement: {path}")
        os.replace(staged, path)
        _sync_directory(path.parent)
    finally:
        staged.unlink(missing_ok=True)


def remove_verified(path: Path, expected: str) -> None:
    check(hash_file(path) == expected, f"File changed before removal: {path}")
    path.unlink()
    _sync_directory(path.parent)


@contextmanager
def state_lock(state: Path, forbidden_parents: Iterable[Path] = ()) -> Iterator[None]:
    """Serialize changes across fixes sharing a state directory."""
    resolved = state.resolve()
    for parent in forbidden_parents:
        check(
            not resolved.is_relative_to(parent.resolve()),
            f"Keep the state directory outside {parent}",
        )
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = state / "install.lock"
    is_regular(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        check(stat.S_ISREG(os.fstat(fd).st_mode), f"Invalid lock file: {path}")
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def require_idle() -> None:
    """Match the truncated Linux process names used under Proton."""
    for process in Path("/proc").glob("[0-9]*"):
        if int(process.name) == os.getpid():
            continue
        try:
            name = (process / "comm").read_text(errors="replace").strip().lower()
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        if name.startswith(("dd1 mod manager", "darkest.exe", "steam_workshop_")):
            raise RuntimeError(f"Close DD1 and its manager before making changes ({name})")


def ensure_built(artifact: Path, label: str) -> bytes:
    if not is_regular(artifact):
        subprocess.run(["bash", ROOT / "tools/build.sh"], check=True)
        check(is_regular(artifact), f"Missing {label} after build: {artifact}")
    return artifact.read_bytes()


@dataclass(frozen=True)
class Context:
    game: Path
    prefix: Path
    state: Path
    wine: Path | None = None
    # Fix IDs selected for a CLI change under one state lock.
    batch: frozenset[str] = frozenset()


Action = Literal["install", "uninstall"]
Change = Callable[[], str]
Status = Literal["stock", "installed", "unknown"]


@dataclass(frozen=True)
class StatusReport:
    fix_id: str
    state: Status
    target: Path
    details: tuple[tuple[str, str], ...]


class Fix(ABC):
    """Single-fix operations take the lock themselves.

    For a batch, hold one state_lock across all fixes, collect every preflight
    result, then call each result to apply the validated changes.
    """

    id: str
    summary: str

    @abstractmethod
    def forbidden_state_parents(self, ctx: Context) -> tuple[Path, ...]: ...

    @abstractmethod
    def status(self, ctx: Context) -> StatusReport: ...

    @abstractmethod
    def preflight(self, ctx: Context, action: Action) -> Any:
        """Validate without changing targets or state. Return a zero-argument operation."""

    def _run(self, ctx: Context, action: Action) -> str:
        with state_lock(ctx.state, self.forbidden_state_parents(ctx)):
            apply: Change = self.preflight(ctx, action)
            return apply()

    def install(self, ctx: Context) -> str:
        return self._run(ctx, "install")

    def uninstall(self, ctx: Context) -> str:
        return self._run(ctx, "uninstall")
