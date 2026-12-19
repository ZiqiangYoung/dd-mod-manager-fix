#!/usr/bin/env python3
"""Fix the file descriptor limit issue in DD1 Mod Manager 0.9.22 on Linux/Proton."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import struct
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import NamedTuple

VERSION = "0.1.0"
COMMAND = "fix-proton-fd-range-overflow"
SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
BUILD = ROOT / "build"
SHARE = Path.home() / ".local/share"
STEAM = SHARE / "Steam"
GAME = STEAM / "steamapps/common/DarkestDungeon"
STATE = SHARE / "dd-mod-manager-fix"

NAME = "DD1 Mod Manager Desktop.exe"
DLL = "fix_proton_fd_range_overflow.dll"
PROBE = BUILD / DLL
HELPER = Path("tools/mod_manager/addons/steam_workshop/bin/steam_workshop_helper.exe")
API = HELPER.with_name("steam_api64.dll")

ORIGINAL = "bbf2963a5b9ef1458e4c9dba5d7e3da1d4a743decbc2d0188c0e4d55276e1c69"
HELPER_HASH = "ecfcda6a2b196fcbdc9200196f95f95bf9068da638aa0829fb42c8abc65ac311"
API_HASH = "46688ecd8849a86bf8b807c5de1adbb8b8dddaa48583d68b3518b72c77c15bd0"

GATE = "scripts/services/SteamSessionGate.gd"
ALIAS = "scripts/services/OriginalSteamSessionGate.gd.remap"
CACHE = ".godot/global_script_class_cache.cfg"
LIST = ".godot/extension_list.cfg"
EXT = "fix_proton_fd_range_overflow.gdextension"

HEADER = struct.Struct("<4s5IQQ")
ENTRY = struct.Struct("<QQ16sI")
TRAILER = struct.Struct("<Q4s")
UINT = struct.Struct("<I")


def backup_path(state: Path) -> Path:
    return state / f"original-{ORIGINAL}.exe"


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
        check(hash_file(path) == expected, f"File changed during install: {path}")
        os.replace(staged, path)
        _sync_directory(path.parent)
    finally:
        staged.unlink(missing_ok=True)


def remove_verified(path: Path, expected: str) -> None:
    check(hash_file(path) == expected, f"File changed before removal: {path}")
    path.unlink()
    _sync_directory(path.parent)


class Entry(NamedTuple):
    offset: int
    size: int
    md5: bytes
    flags: int


class Package(NamedTuple):
    start: int
    base: int
    table: int
    files: dict[str, Entry]


def unpack(buf: bytes | bytearray) -> Package:
    """Read the relative-offset, unencrypted PCK format used by this manager."""
    end = len(buf) - TRAILER.size
    if end < HEADER.size:
        raise ValueError("Truncated Godot package")
    raw_size, trailer = TRAILER.unpack_from(buf, end)
    start = end - raw_size
    if start < 0 or raw_size < HEADER.size or trailer != b"GDPC":
        raise ValueError("Invalid Godot package trailer")
    magic, version, major, minor, _, flags, base, table = HEADER.unpack_from(buf, start)
    if (magic, version, major, minor, flags) != (b"GDPC", 4, 4, 7, 2):
        raise ValueError("Unexpected Godot package format")
    if not HEADER.size <= base <= table <= raw_size - UINT.size:
        raise ValueError("Invalid Godot package bounds")

    pos = start + table
    (count,) = UINT.unpack_from(buf, pos)
    pos += UINT.size
    files = {}
    for _ in range(count):
        if pos + UINT.size > end:
            raise ValueError("Truncated PCK directory")
        (length,) = UINT.unpack_from(buf, pos)
        pos += UINT.size
        if not length or length % 4 or pos + length + ENTRY.size > end:
            raise ValueError("Invalid PCK directory entry")
        name = buf[pos : pos + length].rstrip(b"\0").decode()
        pos += length
        entry = Entry(*ENTRY.unpack_from(buf, pos))
        pos += ENTRY.size
        if not name or "\0" in name or name in files or entry.flags:
            raise ValueError(f"Unexpected PCK entry: {name!r}")
        if base + entry.offset + entry.size > table:
            raise ValueError(f"PCK entry out of bounds: {name}")
        files[name] = entry
    return Package(start, start + base, start + table, files)


def _pck_section(data: bytes, start: int) -> int:
    """Locate the one PE section describing the original embedded file bytes."""
    if start < 64 or data[:2] != b"MZ":
        raise ValueError("Missing DOS header")
    (pe,) = UINT.unpack_from(data, 0x3C)
    if pe + 24 > start or data[pe : pe + 4] != b"PE\0\0":
        raise ValueError("Invalid PE header")
    (count,) = struct.unpack_from("<H", data, pe + 6)
    (optional_size,) = struct.unpack_from("<H", data, pe + 20)
    first = pe + 24 + optional_size
    if first + count * 40 > start:
        raise ValueError("Invalid PE section table")
    sections = [
        pos
        for pos in range(first, first + count * 40, 40)
        if data[pos : pos + 8] == b"pck" + bytes(5)
    ]
    if len(sections) != 1:
        raise ValueError("Expected exactly one PE pck section")
    section = sections[0]
    if struct.unpack_from("<II", data, section + 16) != (len(data) - start, start):
        raise ValueError("Unexpected PE pck section bounds")
    return section


def patch_manager(original: bytes) -> bytes:
    """Patch the embedded Godot PCK in a verified local executable."""
    if digest(original) != ORIGINAL:
        raise ValueError("Unsupported desktop manager, expected stock DD1 MM 0.9.22")
    start, base, table, files = unpack(original)
    section = _pck_section(original, start)
    required = {GATE + ".remap", CACHE, LIST}
    if not required.issubset(files) or {GATE, ALIAS, EXT}.intersection(files):
        raise ValueError("Unexpected manager resource layout")
    out = bytearray(original[:table])

    def get(name: str) -> bytes:
        entry = files[name]
        begin = base + entry.offset
        return original[begin : begin + entry.size]

    def add(name: str, data: bytes) -> None:
        out.extend(bytes(-len(out) % 16))
        # MD5 is the PCK entry checksum. Stock files are verified with SHA-256.
        checksum = hashlib.md5(data, usedforsecurity=False).digest()
        files[name] = Entry(len(out) - base, len(data), checksum, 0)
        out.extend(data)

    # Redirect the public gate only. The original .gdc remains the base class.
    cache = get(CACHE)
    if cache.count(GATE.encode()) != 1 or EXT.encode() in get(LIST):
        raise ValueError("Unexpected manager class cache or extension list")
    files[ALIAS] = files.pop(GATE + ".remap")
    add(CACHE, cache.replace(GATE.encode(), ALIAS.removesuffix(".remap").encode()))
    add(GATE, (SRC / "SessionGate.gd").read_bytes())
    add(EXT, (SRC / EXT).read_bytes())
    add(LIST, get(LIST).rstrip() + b"\nres://" + EXT.encode() + b"\n")

    out.extend(bytes(-len(out) % 16))
    struct.pack_into("<Q", out, start + 32, len(out) - start)
    out.extend(UINT.pack(len(files)))
    for name, entry in sorted(files.items()):
        path = name.encode()
        path += bytes(-len(path) % 4)
        out.extend(UINT.pack(len(path)) + path + ENTRY.pack(*entry))
    out.extend(bytes(-(len(out) + TRAILER.size) % 16))
    out.extend(TRAILER.pack(len(out) - start, b"GDPC"))
    UINT.pack_into(out, section + 16, len(out) - start)
    if unpack(out).files != files:
        raise ValueError("Directory verification failed")
    return bytes(out)


@dataclass(frozen=True)
class Record:
    """Recovery data saved before modifying the manager and probe."""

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
            and record.original == ORIGINAL
            and record.patched != ORIGINAL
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
    check(hash_file(game / HELPER) == HELPER_HASH, "Wrong or missing Workshop helper")
    check(hash_file(game / API) == API_HASH, "Wrong or missing Steam API")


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
        current = hash_file(game / NAME)
        if current is None:
            raise RuntimeError(f"No manager found in {game}")
        path = state / "install.json"
        checksum = hash_file(path)
        saved = Record.load(path, checksum) if checksum else None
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

    def status(self) -> str:
        result = "unknown"
        if self.current == ORIGINAL and self.old_dll is None:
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
        print(f"Original backup verified {hash_file(self.backup) == ORIGINAL}")
        return result

    def check_target(self) -> None:
        if self.saved:
            check(
                self.saved.target == str(self.exe),
                "Saved state belongs to a different installation",
            )
        check(
            self.current == ORIGINAL
            or (self.saved is not None and self.current == self.saved.patched),
            "Unknown manager version. Will not overwrite it.",
        )
        check(
            self.old_dll is None or (self.saved is not None and self.old_dll == self.saved.dll),
            "Unknown DLL. Will not overwrite or remove it.",
        )

    def uninstall(self) -> None:
        if self.current == ORIGINAL and self.old_dll is None:
            print("Stock installation, no action needed.")
            return
        if not self.saved:
            raise RuntimeError("Missing installation record")
        if self.current != ORIGINAL:
            stock = read_verified(self.backup, ORIGINAL)
            write_atomic(self.exe, stock, self.current, self.saved.mode)
        check(hash_file(self.exe) == ORIGINAL, "Restore failed")
        if self.old_dll is not None:
            remove_verified(self.dll, self.saved.dll)
        print("Restored and verified original manager. Backup retained.")

    def install(self) -> None:
        verify_dependencies(self.game)
        if not is_regular(PROBE):
            print("Building the native extension...", flush=True)
            subprocess.run(["bash", ROOT / "tools/build.sh"], check=True)
            check(is_regular(PROBE), f"Missing build output: {PROBE}")
        probe = PROBE.read_bytes()
        check(
            probe.startswith(b"MZ") and b"fix_proton_fd_range_overflow_init" in probe,
            "Invalid probe. Rebuild using bash tools/build.sh",
        )
        probe_hash = digest(probe)
        check(self.old_dll in (None, probe_hash), "Revert the previous patch before upgrading.")
        mode = stat.S_IMODE(self.exe.stat().st_mode)
        check(mode <= 0o777, "Unexpected special permission bits on the manager")

        if is_regular(self.backup):
            stock = read_verified(self.backup, ORIGINAL)
        else:
            check(self.current == ORIGINAL, "Original backup not available")
            stock = read_verified(self.exe, ORIGINAL)
            write_atomic(self.backup, stock)
        payload = patch_manager(stock)
        patched = digest(payload)
        if self.current == patched and self.old_dll == probe_hash:
            print("Already installed and verified.")
            return
        check(self.current == ORIGINAL, "Revert the previous patch before upgrading.")

        # Persist recovery data before changing either target. An interrupted
        # install can then be undone even if only the DLL reached the game.
        require_idle()
        record = Record(str(self.exe), ORIGINAL, patched, probe_hash, mode)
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
                and hash_file(self.exe) == ORIGINAL
                and hash_file(self.dll) == probe_hash
            ):
                remove_verified(self.dll, probe_hash)
            raise
        print("Installed and verified. Original saved to", self.backup)


def manage(action: str, game: Path = GAME, state: Path = STATE) -> str | None:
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


def main() -> int:
    parser = argparse.ArgumentParser(
        prog=COMMAND,
        description=__doc__,
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    parser.add_argument(
        "action",
        choices=["status", "install", "uninstall"],
        nargs="?",
        default="status",
        help="Check, install or remove the patch",
    )
    parser.add_argument("--game-dir", type=Path, default=GAME, help="Darkest Dungeon directory")
    parser.add_argument(
        "--state-dir", type=Path, default=STATE, help="Backup and installation state"
    )
    args = parser.parse_args()
    try:
        manage(args.action, args.game_dir.expanduser(), args.state_dir.expanduser())
    except subprocess.CalledProcessError:
        # The build script has already reported the compiler error on stderr.
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"{parser.prog}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
