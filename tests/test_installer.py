import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src import fix_proton_fd_range_overflow as fix
from src.fix_proton_fd_range_overflow import digest, write_atomic
from tests.fixtures import manager


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.game = self.root / "test game"
        self.state = self.root / "test state"
        self.record = self.state / "install.json"
        self.exe = self.game / fix.NAME
        self.dll = self.game / fix.DLL
        self.probe = self.root / "probe.dll"
        self.stock = manager()
        (self.game / fix.HELPER).parent.mkdir(parents=True)
        (self.game / fix.HELPER).write_bytes(b"helper")
        (self.game / fix.API).write_bytes(b"api")
        self.exe.write_bytes(self.stock)
        self.exe.chmod(0o751)
        self.probe.write_bytes(b"MZ\0fix_proton_fd_range_overflow_init\0")
        self.enterContext(
            patch.multiple(
                fix,
                ORIGINAL=digest(self.stock),
                HELPER_HASH=digest(b"helper"),
                API_HASH=digest(b"api"),
                PROBE=self.probe,
            )
        )
        self.backup = fix.backup_path(self.state)
        self.idle = self.enterContext(patch.object(fix, "require_idle"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def manage(self, action):
        return fix.manage(action, self.game, self.state)

    def test_status_does_not_create_state_or_require_build(self):
        self.probe.unlink()
        self.assertEqual(self.manage("status"), "stock")
        self.assertFalse(self.state.exists())
        self.idle.assert_not_called()

    def test_only_build_missing_probe_on_install(self):
        probe = self.probe.read_bytes()
        self.probe.unlink()
        with patch.object(subprocess, "run") as build:
            build.side_effect = lambda *args, **kwargs: self.probe.write_bytes(probe)
            self.manage("install")
            self.manage("install")
            self.assertEqual(self.dll.read_bytes(), probe)
            self.probe.unlink()
            self.manage("uninstall")
            build.assert_called_once_with(["bash", fix.ROOT / "tools/build.sh"], check=True)
            self.assertEqual(self.exe.read_bytes(), self.stock)

    def test_failed_build_leaves_game_unchanged(self):
        self.probe.unlink()
        error = subprocess.CalledProcessError(1, "bash")
        with (
            patch.object(subprocess, "run", side_effect=error),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            self.manage("install")
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.record.exists())
        self.assertFalse(self.dll.exists())
        self.assertEqual(self.exe.read_bytes(), self.stock)

    def test_install_reinstall_and_restore(self):
        self.manage("install")
        patched = self.exe.read_bytes()
        self.assertNotEqual(patched, self.stock)
        self.assertEqual(self.manage("status"), "installed")
        self.assertEqual(self.backup.read_bytes(), self.stock)
        self.assertEqual(stat.S_IMODE(self.backup.stat().st_mode), 0o600)
        self.assertEqual(self.dll.read_bytes(), self.probe.read_bytes())
        with patch.object(fix, "write_atomic") as write:
            self.manage("install")
            write.assert_not_called()
        self.manage("uninstall")
        self.manage("uninstall")
        self.assertEqual(self.manage("status"), "stock")
        self.assertEqual(self.exe.read_bytes(), self.stock)
        self.assertEqual(stat.S_IMODE(self.exe.stat().st_mode), 0o751)
        self.assertFalse(self.dll.exists())
        self.manage("install")
        self.assertEqual(self.exe.read_bytes(), patched)
        self.assertEqual(self.backup.read_bytes(), self.stock)

    def test_dependency_and_build_checks_precede_backup(self):
        for path in (self.game / fix.HELPER, self.game / fix.API, self.probe):
            with self.subTest(path=path):
                good = path.read_bytes()
                path.write_bytes(b"unexpected")
                with self.assertRaises(RuntimeError):
                    self.manage("install")
                self.assertFalse(self.backup.exists())
                self.assertEqual(self.exe.read_bytes(), self.stock)
                self.assertFalse(self.dll.exists())
                path.write_bytes(good)

    def test_refuse_foreign_files_after_install(self):
        self.manage("install")
        for path in (self.exe, self.dll):
            with self.subTest(path=path):
                saved = path.read_bytes()
                path.write_bytes(b"new version")
                self.assertEqual(self.manage("status"), "unknown")
                for action in ("install", "uninstall"):
                    with self.assertRaisesRegex(RuntimeError, "Unknown"):
                        self.manage(action)
                    self.assertEqual(path.read_bytes(), b"new version")
                path.write_bytes(saved)

    def test_do_not_claim_existing_dll(self):
        self.dll.write_bytes(self.probe.read_bytes())
        self.assertEqual(self.manage("status"), "unknown")
        with self.assertRaisesRegex(RuntimeError, "Unknown DLL"):
            self.manage("install")
        self.assertFalse(self.record.exists())

    def test_corrupt_or_missing_backup_blocks_restore(self):
        self.manage("install")
        patched = self.exe.read_bytes()
        self.backup.write_bytes(b"bad backup")
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                self.manage("uninstall")
            self.assertEqual(self.exe.read_bytes(), patched)
            self.assertEqual(self.dll.read_bytes(), self.probe.read_bytes())
            self.backup.unlink(missing_ok=True)

    def test_recover_when_steam_has_restored_only_the_exe(self):
        self.manage("install")
        self.exe.write_bytes(self.stock)
        self.assertEqual(self.manage("status"), "unknown")
        self.probe.unlink()
        self.manage("uninstall")
        self.assertFalse(self.dll.exists())
        self.assertEqual(self.exe.read_bytes(), self.stock)

    def test_state_is_bound_to_one_installation(self):
        self.manage("install")
        record = json.loads(self.record.read_bytes())
        record["target"] = str(self.root / "other" / fix.NAME)
        self.record.write_text(json.dumps(record))
        self.assertEqual(self.manage("status"), "unknown")
        with self.assertRaisesRegex(RuntimeError, "different installation"):
            self.manage("uninstall")
        self.assertEqual(digest(self.exe.read_bytes()), record["patched"])

    def test_invalid_state_cannot_change_permissions_or_files(self):
        self.manage("install")
        patched = self.exe.read_bytes()
        record = json.loads(self.record.read_bytes())
        for change in ({"mode": 0o4755}, {"original": "x"}, {"dll": None}, {"patched": 1}):
            with self.subTest(change=change):
                self.record.write_text(json.dumps(record | change))
                with self.assertRaisesRegex(RuntimeError, "Invalid installation record"):
                    self.manage("uninstall")
                self.assertEqual(self.exe.read_bytes(), patched)
                self.assertTrue(self.dll.is_file())

    def test_symlinks_to_targets_and_state_are_refused(self):
        self.state.mkdir()
        for path in (self.dll, self.backup, self.record, self.state / "install.lock"):
            with self.subTest(path=path):
                path.unlink(missing_ok=True)
                path.symlink_to(self.root / "missing")
                with self.assertRaisesRegex(RuntimeError, "symlink"):
                    self.manage("install")
                self.assertTrue(path.is_symlink())
                path.unlink()
        self.assertEqual(self.exe.read_bytes(), self.stock)
        self.assertFalse((self.root / "missing").exists())

    def test_busy_manager_stops_install_before_and_after_pack(self):
        for calls in ([RuntimeError("busy")], [None, RuntimeError("busy")]):
            with self.subTest(calls=len(calls)):
                self.idle.side_effect = calls
                with self.assertRaisesRegex(RuntimeError, "busy"):
                    self.manage("install")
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
                    self.manage("install")
                self.assertEqual(self.exe.read_bytes(), self.stock)
                self.assertEqual(self.backup.read_bytes(), self.stock)
                self.assertFalse(self.dll.exists())
                self.assertEqual(self.manage("status"), "stock")

    def test_staged_write_refuses_changed_destination_and_cleans_up(self):
        with self.assertRaisesRegex(RuntimeError, "changed"):
            write_atomic(self.exe, b"replacement", digest(b"previous version"))
        self.assertEqual(self.exe.read_bytes(), self.stock)
        self.assertFalse(list(self.game.glob(".fix-proton-fd-range-overflow.*")))

    def cli(self, *args, check=True):
        return subprocess.run(
            [fix.ROOT / "fix-proton-fd-range-overflow", *args],
            cwd=self.root,
            env={**os.environ, "HOME": str(self.root), "COLUMNS": "200"},
            capture_output=True,
            text=True,
            check=check,
        )

    def test_cli_help_and_version(self):
        help_text = self.cli("--help").stdout
        self.assertIn(str(self.root / ".local/share/dd-mod-manager-fix"), help_text)
        for arg in ("fix-proton-fd-range-overflow", "status", "install", "uninstall", "--version"):
            self.assertIn(arg, help_text)
        self.assertEqual(
            self.cli("--version").stdout.strip(), f"fix-proton-fd-range-overflow {fix.VERSION}"
        )

    def test_cli_respects_explicit_paths_from_another_directory(self):
        paths = ["--game-dir", self.game, "--state-dir", self.state]
        # The separate process uses production hashes, so our fixture is unknown.
        status = self.cli("status", *paths).stdout
        self.assertIn(f"unknown  {self.exe}", status)
        self.assertEqual(self.cli(*paths).stdout, status)
        self.assertFalse(self.state.exists())
        for action in ("install", "uninstall"):
            result = self.cli(action, *paths, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn("Unknown manager version", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(self.exe.read_bytes(), self.stock)
