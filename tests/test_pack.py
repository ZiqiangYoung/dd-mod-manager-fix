import hashlib
import struct
import unittest
from unittest.mock import patch

from dd1_status_fix import config, pack
from dd1_status_fix.files import digest
from tests.fixtures import BYTECODE, SECTION, START, manager


def build_fixture(data: bytes) -> bytes:
    with patch.object(config, "ORIGINAL", digest(data)):
        return pack.build(data)


class PackTests(unittest.TestCase):
    def test_redirect_preserves_bytecode_and_other_files(self):
        original = manager()
        before = pack.unpack(original)
        result = build_fixture(original)
        after = pack.unpack(result)
        self.assertEqual(result, build_fixture(original))
        self.assertEqual(len(result) % 16, 0)
        self.assertEqual(
            struct.unpack_from("<II", result, SECTION + 16), (len(result) - START, START)
        )
        self.assertEqual(after.start, before.start)
        self.assertEqual(after.base, before.base)
        self.assertNotIn(pack.GATE + ".remap", after.files)
        self.assertEqual(after.files[pack.ALIAS], before.files[pack.GATE + ".remap"])

        def read(name):
            entry = after.files[name]
            begin = after.base + entry.offset
            return result[begin : begin + entry.size]

        for name, entry in after.files.items():
            self.assertEqual(entry.offset % 16, 0)
            self.assertEqual(entry.md5, hashlib.md5(read(name), usedforsecurity=False).digest())
        for name in (BYTECODE, "untouched"):
            entry = before.files[name]
            begin = before.base + entry.offset
            self.assertEqual(after.files[name], entry)
            self.assertEqual(read(name), original[begin : begin + entry.size])
        self.assertEqual(read(pack.CACHE), b"res://scripts/services/DD1OriginalGate.gd")
        self.assertEqual(
            read(pack.LIST), b"res://example.gdextension\nres://dd1_status.gdextension\n"
        )
        self.assertEqual(read(pack.GATE), (config.GODOT / "SessionGate.gd").read_bytes())
        self.assertEqual(read(pack.EXT), (config.GODOT / "status.gdextension").read_bytes())

    def test_reject_unrecognized_stock_before_parsing(self):
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            pack.build(manager())

    def test_missing_class_reference(self):
        with self.assertRaisesRegex(ValueError, "class cache"):
            build_fixture(manager(cache=b"renamed.gd"))

    def test_reject_malformed_container(self):
        stock = manager()
        table = pack.unpack(stock).table
        (name_length,) = struct.unpack_from("<I", stock, table + 4)
        entry = table + 8 + name_length
        for offset in (
            0,
            0x3C,
            0x80,
            SECTION,
            SECTION + 16,
            START,
            START + 20,
            START + 24,
            START + 32,
            table,
            table + 4,
            entry,
            entry + 32,
            len(stock) - 12,
            len(stock) - 4,
        ):
            with self.subTest(offset=offset):
                corrupt = bytearray(stock)
                struct.pack_into("<I", corrupt, offset, 0xFFFFFFFF)
                with self.assertRaises(ValueError):
                    build_fixture(bytes(corrupt))

    def test_truncated_trailer(self):
        for data in (b"", bytes(12), manager()[:-1]):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                pack.unpack(data)
