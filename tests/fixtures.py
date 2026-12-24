"""Synthetic installations for offline tests. No game assets or tools are needed."""

import hashlib
import struct
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from src.core import Context, digest
from src.fixes.fd_range import fix, pck
from src.fixes.powershell_shim import fix as shim
from src.fixes.workshop_ready import builds
from src.fixes.workshop_ready import fix as workshop

SECTION = 0x80 + 24
START = 0x200
SCRIPT = "scripts/services/SteamSessionGate.gd"
BYTECODE = "scripts/services/SteamSessionGate.gdc"


def manager(*, cache: bytes = SCRIPT.encode()) -> bytes:
    contents = {
        ".godot/extension_list.cfg": b"res://example.gdextension\n",
        ".godot/global_script_class_cache.cfg": b"res://" + cache,
        SCRIPT + ".remap": b"res://" + BYTECODE.encode(),
        BYTECODE: b"opaque bytes of the original script",
        "untouched": b"untouched data",
    }
    data = bytearray(START)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    struct.pack_into("<4sHH", data, 0x80, b"PE\0\0", 0x8664, 1)
    data[SECTION : SECTION + 3] = b"pck"
    data.extend(struct.pack("<4s5IQQ", b"GDPC", 4, 4, 7, 0, 2, 112, 0))
    data.extend(bytes(112 - 40))

    directory = bytearray(struct.pack("<I", len(contents)))
    for name, payload in contents.items():
        path = name.encode()
        path += bytes(-len(path) % 4)
        checksum = hashlib.md5(payload, usedforsecurity=False).digest()
        directory.extend(struct.pack("<I", len(path)) + path)
        directory.extend(struct.pack("<QQ16sI", len(data) - START - 112, len(payload), checksum, 0))
        data.extend(payload)
        data.extend(bytes(-len(data) % 16))
    struct.pack_into("<Q", data, START + 32, len(data) - START)
    data.extend(directory)
    data.extend(bytes(-(len(data) + 12) % 16))
    data.extend(struct.pack("<Q4s", len(data) - START, b"GDPC"))
    struct.pack_into("<II", data, SECTION + 16, len(data) - START, START)
    return bytes(data)


@contextmanager
def synthetic_game(game: Path, probe: Path):
    """Accept only the synthetic manager and dependencies for this test."""
    stock = manager()
    (game / fix.HELPER).parent.mkdir(parents=True)
    (game / fix.HELPER).write_bytes(b"helper")
    (game / fix.API).write_bytes(b"api")
    (game / fix.NAME).write_bytes(stock)
    (game / fix.NAME).chmod(0o751)
    probe.write_bytes(b"MZ\0ddfix_fd_probe_init\0")
    with (
        patch.object(pck, "ORIGINAL", digest(stock)),
        patch.multiple(fix, HELPER_HASH=digest(b"helper"), API_HASH=digest(b"api"), PROBE=probe),
        patch.object(fix, "require_idle") as idle,
    ):
        yield idle


def proton_prefix(prefix: Path) -> None:
    prefix.mkdir(parents=True)
    (prefix / "system.reg").touch()
    (prefix / "user.reg").touch()


def executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(0o755)
    return path


def snapshot(root: Path) -> dict:
    """Detect changes, including file replacement and creation of empty directories."""
    result = {}
    for path in root.rglob("*"):
        info = path.lstat()
        data = None
        if path.is_symlink():
            data = path.readlink()
        elif path.is_file():
            data = path.read_bytes()
        result[path] = (info.st_ino, info.st_mode, info.st_mtime_ns, data)
    return result


@contextmanager
def synthetic_workshop(game: Path, runtime: Path):
    """Use a test-only pair of Win64 files and a marked runtime artifact."""
    (game / builds.EXE).parent.mkdir(parents=True)
    (game / builds.EXE).write_bytes(b"synthetic game")
    (game / builds.SDL).write_bytes(b"synthetic SDL")
    runtime.write_bytes(
        b"MZ\0SDL_DYNAPI_entry\0" + "DDFIX_WORKSHOP_READY_MOD_PROFILE".encode("utf-16-le")
    )
    pair = digest(b"synthetic game"), digest(b"synthetic SDL")
    with (
        patch.object(builds, "SUPPORTED", {pair: "27064903"}),
        patch.object(workshop, "RUNTIME", runtime),
        patch.object(workshop, "require_idle"),
    ):
        yield


def recorded_shim(ctx: Context, data: bytes) -> None:
    """Model an installed shim and its persisted Wine override without starting Wine."""
    target = ctx.prefix / shim.TARGET
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    ctx.state.mkdir(exist_ok=True)
    record = shim.Record(str(target), str(ctx.prefix), digest(data), None)
    (ctx.state / shim.RECORD).write_bytes(record.encode())
    (ctx.prefix / "user.reg").write_text(
        r"[Software\\Wine\\DllOverrides]" + '\n"powershell.exe"="native"\n'
    )
