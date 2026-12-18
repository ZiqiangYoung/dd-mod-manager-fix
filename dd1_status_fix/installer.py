"""Install or restore a pinned desktop manager while preserving its original backup."""

import fcntl
import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config, pack
from .files import (
    check,
    digest,
    hash_file,
    is_regular,
    read_verified,
    remove_verified,
    write_atomic,
)


@dataclass(frozen=True)
class Record:
    """The existing install.json format, also used for interrupted installs."""

    target: str
    original: str
    patched: str
    dll: str
    mode: int

    @classmethod
    def load(cls, path: Path, checksum: str) -> "Record":
        raw = json.loads(read_verified(path, checksum))
        try:
            record = cls(**raw)
        except TypeError as exc:
            raise ValueError(f"Invalid installation record: {path}") from exc
        valid = (
            isinstance(record.target, str)
            and record.original == config.ORIGINAL
            and record.patched != config.ORIGINAL
            and all(
                isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)
                for s in (record.patched, record.dll)
            )
            and type(record.mode) is int
            and 0 <= record.mode <= 0o777
        )
        check(valid, f"Invalid installation record: {path}")
        return record

    def encode(self) -> bytes:
        return (json.dumps(asdict(self), indent=2) + "\n").encode()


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


def verify_dependencies(game: Path) -> None:
    check(hash_file(game / config.HELPER) == config.HELPER_HASH, "Wrong or missing Workshop helper")
    check(hash_file(game / config.API) == config.API_HASH, "Wrong or missing Steam API")


@dataclass(frozen=True)
class Installation:
    """Snapshot taken under the state lock for changes, or read-only for status."""

    game: Path
    state: Path
    current: str
    old_dll: str | None
    saved: Record | None
    record_hash: str | None

    @classmethod
    def inspect(cls, game: Path, state: Path) -> "Installation":
        current = hash_file(game / config.NAME)
        if current is None:
            raise RuntimeError(f"No manager found in {game}")
        path = state / "install.json"
        checksum = hash_file(path)
        saved = Record.load(path, checksum) if checksum else None
        return cls(game, state, current, hash_file(game / config.DLL), saved, checksum)

    @property
    def exe(self) -> Path:
        return self.game / config.NAME

    @property
    def dll(self) -> Path:
        return self.game / config.DLL

    @property
    def backup(self) -> Path:
        return config.backup_path(self.state)

    def status(self) -> str:
        result = "unknown"
        if self.current == config.ORIGINAL and self.old_dll is None:
            result = "stock"
        elif (
            self.saved
            and self.saved.target == str(self.exe)
            and self.current == self.saved.patched
            and self.old_dll == self.saved.dll
        ):
            result = "installed"
        print(f"{result}  {self.exe}")
        print(f"Desktop sha256 {self.current}\nProbe sha256 {self.old_dll}")
        print(f"Original backup verified {hash_file(self.backup) == config.ORIGINAL}")
        return result

    def check_target(self) -> None:
        if self.saved:
            check(
                self.saved.target == str(self.exe),
                "Saved state belongs to a different installation",
            )
        check(
            self.current == config.ORIGINAL
            or (self.saved is not None and self.current == self.saved.patched),
            "Unknown manager version. Will not overwrite it.",
        )
        check(
            self.old_dll is None or (self.saved is not None and self.old_dll == self.saved.dll),
            "Unknown DLL. Will not overwrite or remove it.",
        )

    def uninstall(self) -> None:
        if self.current == config.ORIGINAL and self.old_dll is None:
            print("Stock installation, no action needed.")
            return
        if not self.saved:
            raise RuntimeError("Missing installation record")
        if self.current != config.ORIGINAL:
            stock = read_verified(self.backup, config.ORIGINAL)
            write_atomic(self.exe, stock, self.current, self.saved.mode)
        check(hash_file(self.exe) == config.ORIGINAL, "Restore failed")
        if self.old_dll is not None:
            remove_verified(self.dll, self.saved.dll)
        print("Restored and verified original manager. Backup retained.")

    def install(self) -> None:
        verify_dependencies(self.game)
        check(is_regular(config.PROBE), "Missing probe. Run bash build.sh first.")
        probe = config.PROBE.read_bytes()
        check(
            probe.startswith(b"MZ") and b"dd1_status_init" in probe,
            "Invalid probe. Rebuild using bash build.sh",
        )
        probe_hash = digest(probe)
        check(self.old_dll in (None, probe_hash), "Revert the previous patch before upgrading.")
        mode = stat.S_IMODE(self.exe.stat().st_mode)
        check(mode <= 0o777, "Unexpected special permission bits on the manager")

        if is_regular(self.backup):
            stock = read_verified(self.backup, config.ORIGINAL)
        else:
            check(self.current == config.ORIGINAL, "Original backup not available")
            stock = read_verified(self.exe, config.ORIGINAL)
            write_atomic(self.backup, stock)
        payload = pack.build(stock)
        patched = digest(payload)
        if self.current == patched and self.old_dll == probe_hash:
            print("Already installed and verified.")
            return
        check(self.current == config.ORIGINAL, "Revert the previous patch before upgrading.")

        # Persist recovery data before changing either target. An interrupted
        # install can then be undone even if only the DLL reached the game.
        require_idle()
        record = Record(str(self.exe), config.ORIGINAL, patched, probe_hash, mode)
        write_atomic(self.state / "install.json", record.encode(), self.record_hash)
        try:
            if self.old_dll is None:
                write_atomic(self.dll, probe, mode=0o755)
            write_atomic(self.exe, payload, self.current, mode)
            check(
                hash_file(self.exe) == patched and hash_file(self.dll) == probe_hash,
                "Installed hash mismatch",
            )
        except BaseException:
            if hash_file(self.exe) == patched:
                write_atomic(self.exe, stock, patched, mode)
            if (
                self.old_dll is None
                and hash_file(self.exe) == config.ORIGINAL
                and hash_file(self.dll) == probe_hash
            ):
                remove_verified(self.dll, probe_hash)
            raise
        print("Installed and verified. Original saved to", self.backup)


def manage(action: str, game: Path = config.GAME, state: Path = config.STATE) -> str | None:
    game, state = game.absolute(), state.absolute()
    if action == "status":
        return Installation.inspect(game, state).status()
    check(action in ("install", "uninstall"), f"Unknown action: {action}")
    check(
        not state.resolve().is_relative_to(game.resolve()),
        "Keep the state directory outside the game",
    )
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = state / "install.lock"
    is_regular(lock_path)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target = Installation.inspect(game, state)
        target.check_target()
        require_idle()
        if action == "install":
            target.install()
        else:
            target.uninstall()
    return None
