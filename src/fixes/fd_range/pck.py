"""Read Godot PCK v4 files and patch the manager's embedded PE section."""

import hashlib
import struct
from pathlib import Path
from typing import NamedTuple

from ...core import digest

ORIGINAL = "bbf2963a5b9ef1458e4c9dba5d7e3da1d4a743decbc2d0188c0e4d55276e1c69"

GATE = "scripts/services/SteamSessionGate.gd"
ALIAS = "scripts/services/OriginalSteamSessionGate.gd.remap"
CACHE = ".godot/global_script_class_cache.cfg"
LIST = ".godot/extension_list.cfg"
EXT = "ddfix_fd_probe.gdextension"

HEADER = struct.Struct("<4s5IQQ")
ENTRY = struct.Struct("<QQ16sI")
TRAILER = struct.Struct("<Q4s")
UINT = struct.Struct("<I")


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
    add(GATE, Path(__file__).with_name("SessionGate.gd").read_bytes())
    add(EXT, Path(__file__).with_name(EXT).read_bytes())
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
