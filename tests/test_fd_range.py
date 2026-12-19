import errno
import json
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import ROOT, Context, digest, write_atomic
from src.fixes.fd_range import FdRangeFix, fix
from tests.fixtures import manager, snapshot, synthetic_game


class FdRangeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.game = self.root / "test game"
        self.state = self.root / "test state"
        self.ctx = Context(self.game, self.root / "unused", self.state)
        self.fix = FdRangeFix()
        self.record = self.state / fix.RECORD
        self.exe = self.game / fix.NAME
        self.dll = self.game / fix.DLL
        self.probe = self.root / "probe.dll"
        self.stock = manager()
        self.idle = self.enterContext(synthetic_game(self.game, self.probe))
        self.backup = fix.backup_path(self.state)

    def test_missing_manager_reports_enoent(self):
        self.exe.unlink()
        for operation in (self.fix.status, self.fix.install, self.fix.uninstall):
            with self.subTest(operation=operation):
                with self.assertRaises(FileNotFoundError) as raised:
                    operation(self.ctx)
                self.assertEqual(raised.exception.errno, errno.ENOENT)
                self.assertEqual(raised.exception.filename, str(self.game))
        self.assertFalse(self.record.exists())

    def test_status_does_not_create_state_or_require_build(self):
        self.probe.unlink()
        report = self.fix.status(self.ctx)
        self.assertEqual(
            (report.fix_id, report.state, report.target), ("fd-range", "stock", self.exe)
        )
        self.assertEqual(dict(report.details)["Desktop SHA-256"], digest(self.stock))
        self.assertFalse(self.state.exists())
        self.idle.assert_not_called()

    def test_installed_status_is_read_only_without_build(self):
        self.fix.install(self.ctx)
        self.probe.unlink()
        self.idle.reset_mock()
        before = snapshot(self.root)
        report = self.fix.status(self.ctx)
        self.assertEqual(report.state, "installed")
        self.assertEqual(dict(report.details)["Original backup verified"], "True")
        self.assertEqual(snapshot(self.root), before)
        self.idle.assert_not_called()

    def test_only_build_missing_probe_on_install(self):
        probe = self.probe.read_bytes()
        self.probe.unlink()
        with patch.object(subprocess, "run") as build:
            build.side_effect = lambda *args, **kwargs: self.probe.write_bytes(probe)
            self.fix.install(self.ctx)
            self.fix.install(self.ctx)
            self.assertEqual(self.dll.read_bytes(), probe)
            self.probe.unlink()
            self.fix.uninstall(self.ctx)
            build.assert_called_once_with(["bash", ROOT / "tools/build.sh"], check=True)
            self.assertEqual(self.exe.read_bytes(), self.stock)

    def test_failed_build_leaves_game_unchanged(self):
        self.probe.unlink()
        error = subprocess.CalledProcessError(1, "bash")
        with (
            patch.object(subprocess, "run", side_effect=error),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            self.fix.install(self.ctx)
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.record.exists())
        self.assertFalse(self.dll.exists())
        self.assertEqual(self.exe.read_bytes(), self.stock)

    def test_install_reinstall_and_restore(self):
        self.fix.install(self.ctx)
        patched = self.exe.read_bytes()
        self.assertNotEqual(patched, self.stock)
        self.assertEqual(self.fix.status(self.ctx).state, "installed")
        self.assertEqual(self.backup.read_bytes(), self.stock)
        self.assertEqual(stat.S_IMODE(self.backup.stat().st_mode), 0o600)
        self.assertEqual(self.dll.read_bytes(), self.probe.read_bytes())
        with patch.object(fix, "write_atomic") as write:
            self.fix.install(self.ctx)
            write.assert_not_called()
        self.fix.uninstall(self.ctx)
        self.assertFalse(self.record.exists())
        self.assertEqual(self.backup.read_bytes(), self.stock)
        self.assertEqual(self.fix.status(self.ctx).state, "stock")
        self.assertEqual(self.fix.uninstall(self.ctx), "Stock installation, no action needed.")
        self.assertEqual(self.exe.read_bytes(), self.stock)
        self.assertEqual(stat.S_IMODE(self.exe.stat().st_mode), 0o751)
        self.assertFalse(self.dll.exists())
        self.fix.install(self.ctx)
        self.assertEqual(self.exe.read_bytes(), patched)
        self.assertEqual(self.backup.read_bytes(), self.stock)

    def test_dependency_and_build_checks_precede_backup(self):
        for path in (self.game / fix.HELPER, self.game / fix.API, self.probe):
            with self.subTest(path=path):
                good = path.read_bytes()
                path.write_bytes(b"unexpected")
                with self.assertRaises(RuntimeError):
                    self.fix.install(self.ctx)
                self.assertFalse(self.backup.exists())
                self.assertEqual(self.exe.read_bytes(), self.stock)
                self.assertFalse(self.dll.exists())
                path.write_bytes(good)

    def test_refuse_foreign_files_after_install(self):
        self.fix.install(self.ctx)
        for path in (self.exe, self.dll):
            with self.subTest(path=path):
                saved = path.read_bytes()
                path.write_bytes(b"new version")
                self.assertEqual(self.fix.status(self.ctx).state, "unknown")
                for operation in (self.fix.install, self.fix.uninstall):
                    with self.assertRaisesRegex(RuntimeError, "Unknown"):
                        operation(self.ctx)
                    self.assertEqual(path.read_bytes(), b"new version")
                path.write_bytes(saved)

    def test_do_not_claim_existing_dll(self):
        self.dll.write_bytes(self.probe.read_bytes())
        self.assertEqual(self.fix.status(self.ctx).state, "unknown")
        with self.assertRaisesRegex(RuntimeError, "Unknown DLL"):
            self.fix.install(self.ctx)
        self.assertFalse(self.record.exists())

    def test_probe_upgrade_requires_restore(self):
        self.fix.install(self.ctx)
        self.probe.write_bytes(self.probe.read_bytes() + b"next version")
        before = snapshot(self.root)
        with self.assertRaisesRegex(RuntimeError, "before upgrading"):
            self.fix.install(self.ctx)
        self.assertEqual(snapshot(self.root), before)
        self.fix.uninstall(self.ctx)
        self.fix.install(self.ctx)
        self.assertEqual(self.dll.read_bytes(), self.probe.read_bytes())

    def test_corrupt_or_missing_backup_blocks_restore(self):
        self.fix.install(self.ctx)
        patched = self.exe.read_bytes()
        self.backup.write_bytes(b"bad backup")
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                self.fix.uninstall(self.ctx)
            self.assertEqual(self.exe.read_bytes(), patched)
            self.assertEqual(self.dll.read_bytes(), self.probe.read_bytes())
            self.backup.unlink(missing_ok=True)

    def test_recover_when_steam_has_restored_only_the_exe(self):
        self.fix.install(self.ctx)
        self.exe.write_bytes(self.stock)
        self.assertEqual(self.fix.status(self.ctx).state, "unknown")
        self.probe.unlink()
        self.fix.uninstall(self.ctx)
        self.assertFalse(self.dll.exists())
        self.assertFalse(self.record.exists())
        self.assertEqual(self.exe.read_bytes(), self.stock)

    def test_uninstall_clears_leftover_record_on_stock_files(self):
        self.fix.install(self.ctx)
        self.exe.write_bytes(self.stock)
        self.dll.unlink()
        self.assertEqual(self.fix.status(self.ctx).state, "unknown")
        self.fix.uninstall(self.ctx)
        self.assertFalse(self.record.exists())
        self.assertEqual(self.backup.read_bytes(), self.stock)
        self.assertEqual(self.fix.status(self.ctx).state, "stock")

    def test_uninstall_rechecks_record_before_restore(self):
        self.fix.install(self.ctx)
        restore = self.fix.preflight(self.ctx, "uninstall")
        self.record.write_bytes(b"changed")
        before = snapshot(self.root)
        with self.assertRaisesRegex(RuntimeError, "Installation record changed"):
            restore()
        self.assertEqual(snapshot(self.root), before)

    def test_state_is_bound_to_one_installation(self):
        self.fix.install(self.ctx)
        record = json.loads(self.record.read_bytes())
        record["target"] = str(self.root / "other" / fix.NAME)
        self.record.write_text(json.dumps(record))
        self.assertEqual(self.fix.status(self.ctx).state, "unknown")
        with self.assertRaisesRegex(RuntimeError, "different installation"):
            self.fix.uninstall(self.ctx)
        self.assertEqual(digest(self.exe.read_bytes()), record["patched"])

    def test_invalid_state_cannot_change_permissions_or_files(self):
        self.fix.install(self.ctx)
        patched = self.exe.read_bytes()
        record = json.loads(self.record.read_bytes())
        for change in ({"mode": 0o4755}, {"original": "x"}, {"dll": None}, {"patched": 1}):
            with self.subTest(change=change):
                self.record.write_text(json.dumps(record | change))
                self.assertEqual(self.fix.status(self.ctx).state, "unknown")
                with self.assertRaisesRegex(RuntimeError, "Invalid installation record"):
                    self.fix.uninstall(self.ctx)
                self.assertEqual(self.exe.read_bytes(), patched)
                self.assertTrue(self.dll.is_file())

    def test_symlinks_to_targets_and_state_are_refused(self):
        self.state.mkdir()
        for path in (self.dll, self.backup, self.record, self.probe, self.exe):
            with self.subTest(path=path):
                original = path.read_bytes() if path.exists() else None
                path.unlink(missing_ok=True)
                path.symlink_to(self.root / "missing")
                with self.assertRaisesRegex(RuntimeError, "symlink"):
                    self.fix.install(self.ctx)
                self.assertTrue(path.is_symlink())
                path.unlink()
                if original is not None:
                    path.write_bytes(original)
        self.assertEqual(self.exe.read_bytes(), self.stock)
        self.assertFalse((self.root / "missing").exists())

    def test_busy_manager_stops_install_before_and_after_pack(self):
        for calls in ([RuntimeError("busy")], [None, RuntimeError("busy")]):
            with self.subTest(calls=len(calls)):
                self.idle.side_effect = calls
                with self.assertRaisesRegex(RuntimeError, "busy"):
                    self.fix.install(self.ctx)
                self.assertEqual(self.exe.read_bytes(), self.stock)
                self.assertFalse(self.dll.exists())
                self.assertFalse(self.record.exists())

    def test_rollback_before_and_after_manager_replace(self):
        for after_replace in (False, True):

            def interrupt(path, data, *args, after_replace=after_replace, **kwargs):
                if path == self.exe and data != self.stock:
                    if after_replace:
                        write_atomic(path, data, *args, **kwargs)
                    raise OSError("injected failure")
                write_atomic(path, data, *args, **kwargs)

            with (
                self.subTest(after_replace=after_replace),
                patch.object(fix, "write_atomic", interrupt),
            ):
                with self.assertRaisesRegex(OSError, "injected failure"):
                    self.fix.install(self.ctx)
                self.assertEqual(self.exe.read_bytes(), self.stock)
                self.assertEqual(self.backup.read_bytes(), self.stock)
                self.assertFalse(self.dll.exists())
                self.assertFalse(self.record.exists())
                self.assertEqual(self.fix.status(self.ctx).state, "stock")

    def fail_manager_write(self, path, *args, **kwargs):
        if path == self.exe:
            raise OSError("install failed")
        write_atomic(path, *args, **kwargs)

    def test_clean_rollback_preserves_preexisting_record(self):
        self.fix.install(self.ctx)
        self.exe.write_bytes(self.stock)
        self.dll.unlink()
        saved = self.record.read_bytes()
        with (
            patch.object(fix, "write_atomic", self.fail_manager_write),
            self.assertRaisesRegex(OSError, "install failed"),
        ):
            self.fix.install(self.ctx)
        self.assertFalse(self.dll.exists())
        self.assertEqual(self.record.read_bytes(), saved)
        self.assertEqual(self.fix.status(self.ctx).state, "unknown")

    def test_failed_rollback_keeps_record_for_uninstall(self):
        with (
            patch.object(fix, "write_atomic", self.fail_manager_write),
            patch.object(fix, "remove_verified", side_effect=OSError("removal failed")),
            self.assertRaisesRegex(OSError, "removal failed"),
        ):
            self.fix.install(self.ctx)
        self.assertEqual(json.loads(self.record.read_bytes())["dll"], digest(self.dll.read_bytes()))
        self.assertEqual(self.fix.status(self.ctx).state, "unknown")
        self.fix.uninstall(self.ctx)
        self.assertFalse(self.dll.exists())
        self.assertFalse(self.record.exists())
        self.assertEqual(self.fix.status(self.ctx).state, "stock")
