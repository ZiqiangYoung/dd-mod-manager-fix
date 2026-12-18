"""Generate a tiny PE/PCK layout from scratch. No game assets are needed."""

import hashlib
import struct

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
