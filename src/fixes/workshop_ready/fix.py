"""Manage the prefix-local Workshop gate. Only the launcher reads active.json."""

import errno
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath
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
from ..powershell_shim import fix as shim
from .builds import GameFiles

ROOT = Path("drive_c/DDModManagerFix/workshop-ready")
DLL = ROOT / "v1/ddfix_workshop_ready.dll"
ACTIVE = ROOT / "active.json"
RECORD = "workshop-ready.json"
RUNTIME = BUILD / DLL.name
SELECTOR = json.dumps(
    {"version": 1, "dll": str(PureWindowsPath(DLL.relative_to(ROOT)))}, separators=(",", ":")
).encode("ascii")
SELECTOR_HASH = digest(SELECTOR)
SHIM_VERSION = "dd-mod-manager-fix powershell-shim 0.3.0".encode("utf-16-le")
SHIM_REQUIRED = "Install or upgrade powershell-shim to 0.3.0 before enabling workshop-ready."


def compatible(data: bytes) -> bool:
    return data.startswith(b"MZ") and (
        SHIM_VERSION + b"\0\0" in data or data.endswith(SHIM_VERSION)
    )


def installed_shim(prefix: Path, state: Path) -> bool:
    try:
        target = shim.Installation.inspect(prefix, state)
        return (
            target.saved is not None
            and shim.saved_override(prefix) == '"native"'
            and compatible(read_verified(target.target, target.saved.sha256))
        )
    except (RuntimeError, ValueError):
        return False


def verify_runtime(data: bytes) -> str:
    # The PE export is checked by tools/check.sh. Also require the v1 protocol marker
    # to distinguish the gate from an unrelated SDL provider.
    check(
        data.startswith(b"MZ")
        and b"SDL_DYNAPI_entry\0" in data
        and "DDFIX_WORKSHOP_READY_MOD_PROFILE".encode("utf-16-le") in data,
        "Invalid workshop-ready DLL. Rebuild using bash tools/build.sh",
    )
    return digest(data)


def check_directories(prefix: Path) -> None:
    # hash_file checks the final component. Do not follow directory links on drive C:.
    directory = (prefix / DLL).parent
    check(directory.resolve() == directory, f"Refusing symlink in runtime path: {directory}")


def check_shim_removal(prefix: Path, state: Path) -> None:
    check_directories(prefix)
    check(
        not is_regular(prefix / ACTIVE) and not is_regular(state / RECORD),
        "Uninstall workshop-ready before removing powershell-shim.",
    )


def remove_empty(directory: Path) -> None:
    try:
        directory.rmdir()
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
            raise


@dataclass(frozen=True)
class Record:
    prefix: str
    target: str
    build: str
    dll: str
    active: str

    @classmethod
    def load(cls, path: Path, checksum: str) -> Self:
        raw = json.loads(read_verified(path, checksum))
        try:
            record = cls(**raw)
        except TypeError as exc:
            raise ValueError(f"Invalid installation record: {path}") from exc
        check(
            isinstance(record.prefix, str)
            and isinstance(record.target, str)
            and isinstance(record.build, str)
            and re.fullmatch("[0-9]+", record.build)
            and isinstance(record.dll, str)
            and re.fullmatch("[0-9a-f]{64}", record.dll)
            and record.active == SELECTOR_HASH,
            f"Invalid installation record: {path}",
        )
        return record

    def encode(self) -> bytes:
        return (json.dumps(asdict(self), indent=2) + "\n").encode()


@dataclass(frozen=True)
class Installation:
    prefix: Path
    record: Path
    saved: Record | None
    record_hash: str | None
    current_dll: str | None
    current_active: str | None

    @classmethod
    def inspect(cls, ctx: Context) -> Self:
        prefix = shim.checked_prefix(ctx.prefix)
        check_directories(prefix)
        path = ctx.state.absolute() / RECORD
        checksum = hash_file(path)
        saved = Record.load(path, checksum) if checksum else None
        if saved:
            check(
                saved.prefix == str(prefix) and saved.target == str(prefix / DLL),
                "Saved state belongs to a different installation",
            )
        return cls(
            prefix, path, saved, checksum, hash_file(prefix / DLL), hash_file(prefix / ACTIVE)
        )

    @property
    def stock(self) -> bool:
        return self.saved is None and self.current_dll is None and self.current_active is None

    @property
    def complete(self) -> bool:
        return (
            self.saved is not None
            and self.current_dll == self.saved.dll
            and self.current_active == self.saved.active
        )

    @property
    def directories(self) -> tuple[Path, ...]:
        root = self.prefix / ROOT
        return root.parent, root, (self.prefix / DLL).parent

    def check_owned(self) -> None:
        for name, current, expected in (
            (DLL.name, self.current_dll, self.saved and self.saved.dll),
            (ACTIVE.name, self.current_active, self.saved and self.saved.active),
        ):
            check(current is None or current == expected, f"Unknown {name}. Refusing to modify it.")

    def recheck(self, ctx: Context) -> None:
        require_idle()
        check(hash_file(self.record) == self.record_hash, "Installation record changed")
        check(Installation.inspect(ctx) == self, "Workshop files changed after preflight")

    def prepare_install(self, ctx: Context) -> Change:
        if shim.PowerShellShimFix.id in ctx.batch:
            # Its preflight already checked ownership and built this candidate.
            check(is_regular(shim.SHIM) and compatible(shim.SHIM.read_bytes()), SHIM_REQUIRED)
        else:
            check(installed_shim(self.prefix, ctx.state), SHIM_REQUIRED)
        build = GameFiles.inspect(ctx.game).build
        if build is None:
            raise RuntimeError("Unsupported or missing Steam Win64 Darkest.exe / SDL2.dll pair")
        require_idle()
        data = ensure_built(RUNTIME, "workshop-ready DLL")
        checksum = verify_runtime(data)
        record = Record(str(self.prefix), str(self.prefix / DLL), build, checksum, SELECTOR_HASH)
        check(
            self.stock or (self.complete and self.saved == record),
            "Uninstall workshop-ready before repairing or upgrading it.",
        )

        def install() -> str:
            self.recheck(ctx)
            check(installed_shim(self.prefix, ctx.state), SHIM_REQUIRED)
            check(GameFiles.inspect(ctx.game).build == build, "Game files changed after preflight")
            check(hash_file(RUNTIME) == checksum, "Workshop DLL changed after preflight")
            if self.complete:
                return "Already installed and verified."
            self.publish(record, data)
            return "Installed and verified workshop-ready."

        return install

    def publish(self, record: Record, data: bytes) -> None:
        dll, active = self.prefix / DLL, self.prefix / ACTIVE
        encoded = record.encode()
        record_hash = digest(encoded)
        created: list[Path] = []
        attempted: list[tuple[Path, str]] = []
        try:
            write_atomic(self.record, encoded)
            check(hash_file(self.record) == record_hash, "Installation record changed")
            for directory in self.directories:
                if not directory.exists():
                    directory.mkdir()
                    created.append(directory)
            check_directories(self.prefix)
            attempted.append((dll, record.dll))
            write_atomic(dll, data, mode=0o755)
            check(hash_file(dll) == record.dll, "Installed DLL hash mismatch")
            attempted.append((active, record.active))
            write_atomic(active, SELECTOR)
            check(hash_file(active) == record.active, "Installed active.json hash mismatch")
            check(hash_file(dll) == record.dll, "Workshop DLL changed during activation")
        except BaseException:
            # A directory sync can fail after os.replace. Retain the recovery
            # record if any managed file cannot be removed safely.
            check_directories(self.prefix)
            for path, expected in reversed(attempted):
                if is_regular(path):
                    remove_verified(path, expected)
            for directory in reversed(created):
                remove_empty(directory)
            if hash_file(self.record) == record_hash:
                remove_verified(self.record, record_hash)
            raise

    def prepare_uninstall(self, ctx: Context) -> Change:
        saved, checksum = self.saved, self.record_hash
        if saved is None or checksum is None:
            return lambda: "Stock installation, no action needed."
        require_idle()

        def uninstall() -> str:
            self.recheck(ctx)
            if self.current_active is not None:
                remove_verified(self.prefix / ACTIVE, saved.active)
            if self.current_dll is not None:
                remove_verified(self.prefix / DLL, saved.dll)
            for directory in reversed(self.directories):
                remove_empty(directory)
            remove_verified(self.record, checksum)
            return "Removed workshop-ready."

        return uninstall


class WorkshopReadyFix(Fix):
    id = "workshop-ready"
    summary = "Wait for required Steam Workshop mods before automatic loading."

    def forbidden_state_parents(self, ctx: Context) -> tuple[Path, ...]:
        return ctx.game, ctx.prefix

    def status(self, ctx: Context) -> StatusReport:
        prefix = shim.checked_prefix(ctx.prefix)
        state: Status = "unknown"
        details = []
        try:
            files = GameFiles.inspect(ctx.game)
            details.extend(
                (
                    ("Steam Win64 build", files.build or "unsupported"),
                    ("Darkest.exe SHA-256", files.exe or "missing"),
                    ("SDL2.dll SHA-256", files.sdl or "missing"),
                )
            )
            ready = installed_shim(prefix, ctx.state)
            details.append(
                ("powershell-shim 0.3.0", "compatible" if ready else "missing or incompatible")
            )
            target = Installation.inspect(ctx)
            details.extend(
                (
                    ("DLL SHA-256", target.current_dll or "missing"),
                    ("active.json SHA-256", target.current_active or "missing"),
                    ("Installation record", "present" if target.saved else "missing"),
                )
            )
            if target.stock:
                state = "stock"
            elif target.complete and target.saved and target.saved.build == files.build and ready:
                state = "installed"
            else:
                target.check_owned()
        except (RuntimeError, ValueError) as exc:
            details.append(("Problem", str(exc)))
        return StatusReport(self.id, state, prefix / ACTIVE, tuple(details))

    def preflight(self, ctx: Context, action: Action) -> Change:
        target = Installation.inspect(ctx)
        check(
            not (target.prefix / DLL).is_relative_to(ctx.game.resolve()),
            "Keep workshop-ready outside the game directory",
        )
        target.check_owned()
        if action == "install":
            return target.prepare_install(ctx)
        if action == "uninstall":
            return target.prepare_uninstall(ctx)
        raise ValueError(f"Unknown action: {action}")
