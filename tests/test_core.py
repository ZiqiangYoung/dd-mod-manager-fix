import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import core


class FileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.root / "target"

    def test_atomic_write_requires_expected_destination_and_cleans_up(self):
        core.write_atomic(self.target, b"first")
        for expected in (None, core.digest(b"stale")):
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(RuntimeError, "changed before replacement"):
                    core.write_atomic(self.target, b"second", expected)
                self.assertEqual(self.target.read_bytes(), b"first")
                self.assertEqual(list(self.root.iterdir()), [self.target])
        core.write_atomic(self.target, b"second", core.digest(b"first"), 0o751)
        self.assertEqual(self.target.read_bytes(), b"second")
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o751)

    def test_failed_replace_cleans_up_staged_file(self):
        with (
            patch.object(os, "replace", side_effect=OSError("interrupted")),
            self.assertRaisesRegex(OSError, "interrupted"),
        ):
            core.write_atomic(self.target, b"new")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_remove_verified_checks_current_contents(self):
        self.target.write_bytes(b"keep")
        with self.assertRaisesRegex(RuntimeError, "changed before removal"):
            core.remove_verified(self.target, core.digest(b"stale"))
        self.assertEqual(self.target.read_bytes(), b"keep")
        core.remove_verified(self.target, core.digest(b"keep"))
        self.assertFalse(self.target.exists())
        with self.assertRaisesRegex(RuntimeError, "changed before removal"):
            core.remove_verified(self.target, core.digest(b"keep"))

    def test_is_regular_refuses_links_even_when_dangling(self):
        self.assertFalse(core.is_regular(self.target))
        link = self.root / "link"
        link.symlink_to(self.target)
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            core.is_regular(link)
        self.target.touch()
        self.assertTrue(core.is_regular(self.target))
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            core.is_regular(link)
        with self.assertRaisesRegex(RuntimeError, "non-regular"):
            core.is_regular(self.root)

    def test_state_lock_checks_resolved_parents_before_creation(self):
        game = self.root / "game"
        prefix = self.root / "prefix"
        prefix.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(prefix)
        for state in (game, game / "state", alias / "subdir/state"):
            with (
                self.subTest(state=state),
                self.assertRaisesRegex(RuntimeError, "outside"),
                core.state_lock(state, [game, prefix]),
            ):
                self.fail("Acquired a forbidden lock")
        self.assertFalse(game.exists())
        self.assertEqual(list(prefix.iterdir()), [])
        state = self.root / "game-state"
        with core.state_lock(state, [game, prefix]):
            self.assertTrue((state / "install.lock").is_file())

    def test_state_lock_refuses_symlink_lockfile(self):
        lock = self.root / "install.lock"
        lock.symlink_to(self.target)
        with self.assertRaisesRegex(RuntimeError, "symlink"), core.state_lock(self.root):
            self.fail("Locked through a symlink")
        self.assertTrue(lock.is_symlink())
        self.assertFalse(self.target.exists())


class IdleTests(unittest.TestCase):
    def test_blocks_manager_game_and_truncated_helper_names(self):
        with (
            patch.object(Path, "glob", return_value=[Path("/proc/123")]),
            patch.object(os, "getpid", return_value=456),
            patch.object(Path, "read_text") as comm,
        ):
            for name in ("DD1 Mod Manager", "Darkest.exe", "steam_workshop_"):
                comm.return_value = name + "\n"
                with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, "Close DD1"):
                    core.require_idle()

    def test_skips_self_unrelated_and_vanishing_processes(self):
        processes = [Path("/proc") / str(i) for i in range(5)]
        with (
            patch.object(Path, "glob", return_value=processes),
            patch.object(os, "getpid", return_value=0),
            patch.object(
                Path,
                "read_text",
                side_effect=["other", FileNotFoundError, PermissionError, ProcessLookupError],
            ) as comm,
        ):
            core.require_idle()
            self.assertEqual(comm.call_count, 4)
