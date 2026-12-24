"""Install and restore the Launch Game bridge in a Proton prefix."""

import errno
import json
import re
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
from .wine import delete_override, get_override, saved_override, set_override, wine_context

SHIM = BUILD / "powershell.exe"
TARGET = Path("drive_c/windows/system32/powershell.exe")
RECORD = "powershell-shim.json"
MARKER = "dd-mod-manager-fix powershell-shim".encode("utf-16-le")


def checked_prefix(prefix: Path) -> Path:
    prefix = prefix.resolve()
    if not (prefix / "system.reg").is_file():
        raise FileNotFoundError(errno.ENOENT, "Proton prefix not found", str(prefix))
    return prefix


def verify_shim(data: bytes) -> str:
    check(data.startswith(b"MZ") and MARKER in data, "Invalid PowerShell shim. Rebuild it.")
    return digest(data)


def restore_override(wine: Path, env: dict[str, str], binary: Path, previous: str | None) -> None:
    if previous is None:
        delete_override(wine, env, binary)
    else:
        set_override(wine, env, binary, previous)
    check(get_override(wine, env, binary) == previous, "Wine override restore failed")


@dataclass(frozen=True)
class Record:
    """Recovery data saved before changing the target or Wine load order."""

    target: str
    prefix: str
    sha256: str
    previous_override: str | None

    @classmethod
    def load(cls, path: Path, checksum: str) -> Self:
        raw = json.loads(read_verified(path, checksum))
        try:
            record = cls(**raw)
        except TypeError as exc:
            raise ValueError(f"Invalid installation record: {path}") from exc
        valid = (
            isinstance(record.target, str)
            and isinstance(record.prefix, str)
            and isinstance(record.sha256, str)
            and re.fullmatch("[0-9a-f]{64}", record.sha256)
            and (
                record.previous_override is None
                or (
                    isinstance(record.previous_override, str)
                    and not re.search(r"[\0\r\n]", record.previous_override)
                )
            )
        )
        check(valid, f"Invalid installation record: {path}")
        return record

    def encode(self) -> bytes:
        return (json.dumps(asdict(self), indent=2) + "\n").encode()


@dataclass(frozen=True)
class Installation:
    prefix: Path
    record: Path
    saved: Record | None
    record_hash: str | None

    @property
    def target(self) -> Path:
        return self.prefix / TARGET

    @classmethod
    def inspect(cls, prefix: Path, state: Path) -> Self:
        path = state.absolute() / RECORD
        checksum = hash_file(path)
        saved = Record.load(path, checksum) if checksum else None
        if saved:
            check(
                saved.prefix == str(prefix) and saved.target == str(prefix / TARGET),
                "Saved state belongs to a different installation",
            )
        return cls(prefix, path, saved, checksum)

    def prepare_install(self, current: str | None, explicit_wine: Path | None) -> Change:
        shim = ensure_built(SHIM, "PowerShell shim")
        checksum = verify_shim(shim)
        saved = self.saved
        check(
            saved is None or saved.sha256 == checksum,
            "Revert the previous patch before upgrading.",
        )
        wine, env = wine_context(self.prefix, explicit_wine)
        if current == checksum and saved_override(self.prefix) == '"native"':
            return lambda: "Already installed and verified."

        def install() -> str:
            require_idle()
            check(hash_file(SHIM) == checksum, "PowerShell shim changed after preflight")
            check(hash_file(self.target) == current, "Target changed after preflight")
            live = get_override(wine, env, SHIM)
            if saved:
                check(live in ("native", saved.previous_override), "Wine override changed")
            record = saved or Record(str(self.target), str(self.prefix), checksum, live)
            data = record.encode()
            write_atomic(self.record, data, self.record_hash)
            updating = False
            try:
                if current is None:
                    self.target.parent.mkdir(parents=True, exist_ok=True)
                    write_atomic(self.target, shim, mode=0o755)
                check(hash_file(self.target) == checksum, "Installed hash mismatch")
                updating = True
                set_override(wine, env, SHIM, "native")
                check(
                    get_override(wine, env, SHIM) == "native", "Wine override verification failed"
                )
            except BaseException:
                # The registry write may have succeeded even if waiting for Wine failed.
                try:
                    if updating and live != "native" and get_override(wine, env, SHIM) == "native":
                        restore_override(wine, env, SHIM, live)
                finally:
                    if current is None and hash_file(self.target) == checksum:
                        remove_verified(self.target, checksum)
                # Keep the recovery record if either rollback step failed.
                if saved is None:
                    remove_verified(self.record, digest(data))
                raise
            return "Installed and verified PowerShell shim."

        return install

    def prepare_uninstall(self, current: str | None, explicit_wine: Path | None) -> Change:
        saved, record_hash = self.saved, self.record_hash
        if saved is None or record_hash is None:
            return lambda: "Stock installation, no action needed."
        binary = self.target
        checksum = saved.sha256
        if current is None:
            check(is_regular(SHIM), "Installed shim missing. Restore or rebuild it to uninstall.")
            binary = SHIM
            checksum = verify_shim(binary.read_bytes())
        wine, env = wine_context(self.prefix, explicit_wine)

        def uninstall() -> str:
            require_idle()
            check(hash_file(self.record) == record_hash, "Installation record changed")
            if current is None:
                check(not is_regular(self.target), "Target appeared after preflight")
            check(hash_file(binary) == checksum, "PowerShell shim changed after preflight")
            live = get_override(wine, env, binary)
            check(live == "native", f"Wine override changed to {live!r}. Refusing to restore it.")
            restore_override(wine, env, binary, saved.previous_override)
            if current is not None:
                remove_verified(self.target, saved.sha256)
            remove_verified(self.record, record_hash)
            return "Removed PowerShell shim and restored the Wine override."

        return uninstall


class PowerShellShimFix(Fix):
    id = "powershell-shim"
    summary = "Bridge Launch Game Start-Process calls under Proton."

    def forbidden_state_parents(self, ctx: Context) -> tuple[Path, ...]:
        return (ctx.prefix,)

    def status(self, ctx: Context) -> StatusReport:
        prefix = checked_prefix(ctx.prefix)
        target = prefix / TARGET
        state: Status = "unknown"
        override = current = "unavailable"
        problem = ()
        try:
            override = saved_override(prefix)
            current = hash_file(target)
            saved = Installation.inspect(prefix, ctx.state).saved
            if current is None and saved is None:
                state = "stock"
            elif saved and current == saved.sha256 and override == '"native"':
                state = "installed"
        except (RuntimeError, ValueError) as exc:
            problem = (("Problem", str(exc)),)
        return StatusReport(
            self.id,
            state,
            target,
            (
                ("Prefix", str(prefix)),
                ("Target SHA-256", current or "missing"),
                ("Wine override", override or "missing"),
                *problem,
            ),
        )

    def preflight(self, ctx: Context, action: Action) -> Change:
        installation = Installation.inspect(checked_prefix(ctx.prefix), ctx.state)
        current = hash_file(installation.target)
        saved = installation.saved
        check(
            current is None or (saved is not None and current == saved.sha256),
            "Unknown powershell.exe. Will not overwrite or remove it.",
        )
        if action == "install":
            require_idle()
            return installation.prepare_install(current, ctx.wine)
        if action == "uninstall":
            from ..workshop_ready.fix import WorkshopReadyFix, check_shim_removal

            if WorkshopReadyFix.id not in ctx.batch:
                check_shim_removal(installation.prefix, ctx.state)
            require_idle()
            remove = installation.prepare_uninstall(current, ctx.wine)

            def uninstall() -> str:
                # Batch preflights run before the dependent fix has been removed.
                check_shim_removal(installation.prefix, ctx.state)
                return remove()

            return uninstall
        raise ValueError(f"Unknown action: {action}")
