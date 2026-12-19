"""Install and restore the native status probe for DD1 Mod Manager 0.9.22."""

import errno
import json
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Self

from ...core import (
    BUILD,
    Action,
    Change,
    Context,
    Fix,
    Status,
    StatusReport,
    check,
    digest,
    ensure_built,
    hash_file,
    is_regular,
    read_verified,
    remove_verified,
    require_idle,
    write_atomic,
)
from . import pck

NAME = "DD1 Mod Manager Desktop.exe"
DLL = "ddfix_fd_probe.dll"
PROBE = BUILD / DLL
RECORD = "fd-range.json"
HELPER = Path("tools/mod_manager/addons/steam_workshop/bin/steam_workshop_helper.exe")
API = HELPER.with_name("steam_api64.dll")

HELPER_HASH = "ecfcda6a2b196fcbdc9200196f95f95bf9068da638aa0829fb42c8abc65ac311"
API_HASH = "46688ecd8849a86bf8b807c5de1adbb8b8dddaa48583d68b3518b72c77c15bd0"


def backup_path(state: Path) -> Path:
    return state / f"original-{pck.ORIGINAL}.exe"


@dataclass(frozen=True)
class Record:
    """Recovery data saved before modifying the manager and probe."""

    target: str
    original: str
    patched: str
    dll: str
    mode: int

    @classmethod
    def load(cls, path: Path, checksum: str) -> Self:
        raw = json.loads(read_verified(path, checksum))
        try:
            record = cls(**raw)
        except TypeError as exc:
            raise ValueError(f"Invalid installation record: {path}") from exc
        valid = (
            isinstance(record.target, str)
            and record.original == pck.ORIGINAL
            and record.patched != pck.ORIGINAL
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


def verify_dependencies(game: Path) -> None:
    check(hash_file(game / HELPER) == HELPER_HASH, "Wrong or missing Workshop helper")
    check(hash_file(game / API) == API_HASH, "Wrong or missing Steam API")


@dataclass(frozen=True)
class Installation:
    """Snapshot taken under the state lock for changes, or read-only for status."""

    game: Path
    state: Path
    current: str
    current_dll: str | None
    saved: Record | None
    record_hash: str | None

    @classmethod
    def inspect(cls, ctx: Context) -> Self:
        game, state = ctx.game.absolute(), ctx.state.absolute()
        current = hash_file(game / NAME)
        if current is None:
            raise FileNotFoundError(errno.ENOENT, "No manager found", str(game))
        path = state / RECORD
        checksum = hash_file(path)
        saved = Record.load(path, checksum) if checksum else None
        if saved:
            check(
                saved.target == str(game / NAME),
                "Saved state belongs to a different installation",
            )
        return cls(game, state, current, hash_file(game / DLL), saved, checksum)

    @property
    def exe(self) -> Path:
        return self.game / NAME

    @property
    def dll(self) -> Path:
        return self.game / DLL

    @property
    def backup(self) -> Path:
        return backup_path(self.state)

    @property
    def is_stock(self) -> bool:
        return self.current == pck.ORIGINAL and self.current_dll is None and self.saved is None

    def check_target(self) -> None:
        check(
            self.current == pck.ORIGINAL
            or (self.saved is not None and self.current == self.saved.patched),
            "Unknown manager version. Will not overwrite it.",
        )
        check(
            self.current_dll is None
            or (self.saved is not None and self.current_dll == self.saved.dll),
            "Unknown DLL. Will not overwrite or remove it.",
        )

    def prepare_uninstall(self) -> Change:
        if self.is_stock:
            return lambda: "Stock installation, no action needed."
        saved, record_hash = self.saved, self.record_hash
        if saved is None or record_hash is None:
            raise RuntimeError("Missing installation record")
        stock = read_verified(self.backup, pck.ORIGINAL) if self.current != pck.ORIGINAL else None

        def restore() -> str:
            require_idle()
            check(hash_file(self.state / RECORD) == record_hash, "Installation record changed")
            if stock is not None:
                write_atomic(self.exe, stock, self.current, saved.mode)
            check(hash_file(self.exe) == pck.ORIGINAL, "Restore failed")
            if self.current_dll is not None:
                remove_verified(self.dll, saved.dll)
            remove_verified(self.state / RECORD, record_hash)
            return "Restored and verified original manager. Backup retained."

        return restore

    def prepare_install(self) -> Change:
        verify_dependencies(self.game)
        probe = ensure_built(PROBE, "native probe")
        check(
            probe.startswith(b"MZ") and b"ddfix_fd_probe_init" in probe,
            "Invalid probe. Rebuild using bash tools/build.sh",
        )
        probe_hash = digest(probe)
        check(self.current_dll in (None, probe_hash), "Revert the previous patch before upgrading.")
        mode = stat.S_IMODE(self.exe.stat().st_mode)
        check(mode <= 0o777, "Unexpected special permission bits on the manager")

        backed_up = is_regular(self.backup)
        check(backed_up or self.current == pck.ORIGINAL, "Original backup not available")
        stock = read_verified(self.backup if backed_up else self.exe, pck.ORIGINAL)
        payload = pck.patch_manager(stock)
        patched = digest(payload)
        if self.current == patched and self.current_dll == probe_hash:
            return lambda: "Already installed and verified."
        check(self.current == pck.ORIGINAL, "Revert the previous patch before upgrading.")
        record = Record(str(self.exe), pck.ORIGINAL, patched, probe_hash, mode)

        def install() -> str:
            if backed_up:
                check(hash_file(self.backup) == pck.ORIGINAL, "Original backup changed")
            else:
                write_atomic(self.backup, stock)
            require_idle()
            # Save recovery data before the DLL so an interrupted install can be undone.
            write_atomic(self.state / RECORD, record.encode(), self.record_hash)
            try:
                if self.current_dll is None:
                    write_atomic(self.dll, probe, mode=0o755)
                write_atomic(self.exe, payload, self.current, mode)
                check(
                    hash_file(self.exe) == patched and hash_file(self.dll) == probe_hash,
                    "Installed hash mismatch",
                )
            except BaseException:
                self._rollback(record, stock)
                raise
            return f"Installed and verified. Original saved to {self.backup}"

        return install

    def _rollback(self, record: Record, stock: bytes) -> None:
        if hash_file(self.exe) == record.patched:
            write_atomic(self.exe, stock, record.patched, record.mode)
        if hash_file(self.exe) != pck.ORIGINAL:
            return
        if self.current_dll is None and hash_file(self.dll) == record.dll:
            remove_verified(self.dll, record.dll)
        if self.saved is None and hash_file(self.dll) is None:
            remove_verified(self.state / RECORD, digest(record.encode()))


class FdRangeFix(Fix):
    id = "fd-range"
    summary = "Prevent file descriptor overflow during Steam status checks."

    def forbidden_state_parents(self, ctx: Context) -> tuple[Path, ...]:
        return (ctx.game,)

    def status(self, ctx: Context) -> StatusReport:
        try:
            target = Installation.inspect(ctx)
            backup_verified = hash_file(target.backup) == pck.ORIGINAL
        except (RuntimeError, ValueError) as exc:
            return StatusReport(
                self.id, "unknown", ctx.game.absolute() / NAME, (("Problem", str(exc)),)
            )
        saved = target.saved
        state: Status = "unknown"
        if target.is_stock:
            state = "stock"
        elif saved and target.current == saved.patched and target.current_dll == saved.dll:
            state = "installed"
        return StatusReport(
            self.id,
            state,
            target.exe,
            (
                ("Desktop SHA-256", target.current),
                ("Probe SHA-256", target.current_dll or "missing"),
                ("Original backup verified", str(backup_verified)),
            ),
        )

    def preflight(self, ctx: Context, action: Action) -> Change:
        target = Installation.inspect(ctx)
        target.check_target()
        require_idle()
        if action == "install":
            return target.prepare_install()
        if action == "uninstall":
            return target.prepare_uninstall()
        raise ValueError(f"Unknown action: {action}")
