import errno
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from src.core import ROOT, Context, digest
from src.fixes.powershell_shim import PowerShellShimFix, fix, wine
from tests.fixtures import executable, proton_prefix, snapshot

OVERRIDES = r"[Software\\Wine\\DllOverrides] 123"
BINARY = b"MZ" + "dd-mod-manager-fix powershell-shim 0.2.0".encode("utf-16-le")


class ShimTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prefix = self.root / "测试 pfx"
        proton_prefix(self.prefix)
        self.registry = self.prefix / "user.reg"
        self.wine = executable(self.root / "bin/wine")
        self.ctx = Context(self.root / "unused", self.prefix, self.root / "state", self.wine)
        self.fix = PowerShellShimFix()
        self.target = self.prefix / fix.TARGET
        self.record = self.ctx.state / fix.RECORD
        self.shim = self.root / "powershell.exe"
        self.shim.write_bytes(BINARY)
        self.enterContext(patch.object(fix, "SHIM", self.shim))
        self.idle = self.enterContext(patch.object(fix, "require_idle"))
        self.live = None
        self.run = self.enterContext(patch.object(wine, "_run", side_effect=self.registry_command))
        self.build = self.enterContext(
            patch.object(subprocess, "run", side_effect=AssertionError("Unexpected subprocess"))
        )

    def registry_command(self, command, env):
        """Simulate the PE registry protocol at the process boundary."""
        loader, binary, *args = command
        self.assertEqual(loader, str(self.wine))
        self.assertEqual(env["WINEPREFIX"], str(self.prefix))
        self.assertEqual(Path(binary).read_bytes(), BINARY)
        match args:
            case ["--get-override"]:
                return "MISSING" if self.live is None else f"VALUE:{self.live}"
            case ["--set-override", value]:
                self.live = value
            case ["--delete-override"]:
                self.live = None
            case _:
                self.fail(f"Unexpected Wine command {command}")
        value = "" if self.live is None else f'"powershell.exe"="{self.live}"\n'
        self.registry.write_text(f"{OVERRIDES}\n{value}")
        return ""

    def assert_status(self, state):
        before = snapshot(self.root)
        self.run.reset_mock()
        self.idle.reset_mock()
        report = self.fix.status(self.ctx)
        self.assertEqual(
            (report.fix_id, report.state, report.target), ("powershell-shim", state, self.target)
        )
        self.assertEqual(snapshot(self.root), before)
        self.run.assert_not_called()
        self.idle.assert_not_called()
        return dict(report.details)

    def test_status_stock_and_installed_without_build_or_wine(self):
        self.shim.unlink()
        self.wine.unlink()
        self.assertEqual(self.assert_status("stock")["Wine override"], "missing")
        self.assertFalse(self.ctx.state.exists())
        self.assertFalse((self.prefix / "drive_c").exists())
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(BINARY)
        self.ctx.state.mkdir()
        self.record.write_text(
            json.dumps(
                {
                    "target": str(self.target),
                    "prefix": str(self.prefix),
                    "sha256": digest(BINARY),
                    "previous_override": None,
                }
            )
        )
        self.registry.write_text(f'{OVERRIDES}\n"powershell.exe"="native"\n')
        details = self.assert_status("installed")
        self.assertEqual(details["Wine override"], '"native"')
        self.assertEqual(details["Target SHA-256"], digest(BINARY))

    def test_status_missing_corrupt_and_mismatched_record(self):
        self.fix.install(self.ctx)
        record = json.loads(self.record.read_bytes())
        self.record.unlink()
        self.assert_status("unknown")
        invalid = [
            {"prefix": "other"},
            {"target": "other"},
            {"sha256": "bad"},
            {"previous_override": "native\nbuiltin"},
            {"previous_override": 1},
        ]
        for data in ["{", "null", "{}"] + [json.dumps(record | change) for change in invalid]:
            with self.subTest(data=data):
                self.record.write_text(data)
                self.assertIn("Problem", self.assert_status("unknown"))
                with self.assertRaises((RuntimeError, ValueError)):
                    self.fix.uninstall(self.ctx)
                self.run.assert_not_called()
                self.assertEqual(self.target.read_bytes(), BINARY)

    def test_status_changed_missing_or_symlink_target(self):
        self.fix.install(self.ctx)
        self.target.write_bytes(b"other")
        self.assertEqual(self.assert_status("unknown")["Target SHA-256"], digest(b"other"))
        self.target.unlink()
        self.assertEqual(self.assert_status("unknown")["Target SHA-256"], "missing")
        self.target.symlink_to(self.shim)
        self.assertIn("symlink", self.assert_status("unknown")["Problem"])
        for operation in (self.fix.install, self.fix.uninstall):
            with self.assertRaisesRegex(RuntimeError, "symlink"):
                operation(self.ctx)
        self.assertTrue(self.target.is_symlink())

    def test_status_wrong_or_absent_override(self):
        self.fix.install(self.ctx)
        self.registry.write_text(f'{OVERRIDES}\n"powershell.exe"="builtin"\n')
        self.assertEqual(self.assert_status("unknown")["Wine override"], '"builtin"')
        self.registry.write_text(f'{OVERRIDES}\n[Other]\n"powershell.exe"="native"\n')
        self.assertEqual(self.assert_status("unknown")["Wine override"], "missing")
        self.registry.unlink()
        self.assertEqual(self.assert_status("unknown")["Wine override"], "missing")

    def test_status_missing_prefix(self):
        (self.prefix / "system.reg").unlink()
        with self.assertRaises(FileNotFoundError) as raised:
            self.fix.status(self.ctx)
        self.assertEqual(raised.exception.errno, errno.ENOENT)
        self.assertEqual(raised.exception.filename, str(self.prefix))
        self.assertFalse(self.ctx.state.exists())

    def test_status_unreadable_registry(self):
        denied = PermissionError(errno.EACCES, "denied", str(self.registry))
        with (
            patch.object(Path, "open", side_effect=denied),
            self.assertRaises(PermissionError) as raised,
        ):
            self.fix.status(self.ctx)
        self.assertEqual(raised.exception.errno, errno.EACCES)
        self.assertFalse(self.ctx.state.exists())
        self.run.assert_not_called()

    def test_build_only_when_missing_and_repeated_install_is_read_only(self):
        self.shim.unlink()
        self.build.side_effect = lambda *args, **kwargs: self.shim.write_bytes(BINARY)
        self.fix.install(self.ctx)
        self.assertEqual(self.target.read_bytes(), BINARY)
        self.assertEqual(self.live, "native")
        self.assert_status("installed")
        before = snapshot(self.root)
        self.assertIn("Already installed", self.fix.install(self.ctx))
        self.assertEqual(snapshot(self.root), before)
        self.run.assert_not_called()
        self.build.assert_called_once_with(["bash", ROOT / "tools/build.sh"], check=True)

    def test_invalid_binary_never_reaches_wine(self):
        for data in (BINARY[2:], b"MZ", b"MZdd-mod-manager-fix powershell-shim"):
            with self.subTest(data=data):
                self.shim.write_bytes(data)
                with self.assertRaisesRegex(RuntimeError, "Invalid PowerShell shim"):
                    self.fix.install(self.ctx)
                self.assertFalse(self.target.exists())
                self.assertFalse(self.record.exists())
                self.run.assert_not_called()

    def test_foreign_target_even_if_identical_is_not_claimed(self):
        self.target.parent.mkdir(parents=True)
        for data in (b"foreign", BINARY):
            self.target.write_bytes(data)
            for operation in (self.fix.install, self.fix.uninstall):
                with self.subTest(data=data, operation=operation):
                    with self.assertRaisesRegex(RuntimeError, "Unknown powershell.exe"):
                        operation(self.ctx)
                    self.assertEqual(self.target.read_bytes(), data)
                    self.assertFalse(self.record.exists())
                    self.run.assert_not_called()

    def test_upgrade_requires_uninstall(self):
        self.fix.install(self.ctx)
        self.shim.write_bytes(BINARY + b"next")
        before = snapshot(self.root)
        with self.assertRaisesRegex(RuntimeError, "before upgrading"):
            self.fix.install(self.ctx)
        self.assertEqual(snapshot(self.root), before)

    def test_changed_installed_target_survives_install_and_uninstall(self):
        self.fix.install(self.ctx)
        self.target.write_bytes(b"changed")
        self.run.reset_mock()
        before = snapshot(self.root)
        for operation in (self.fix.install, self.fix.uninstall):
            with self.subTest(operation=operation):
                with self.assertRaisesRegex(RuntimeError, "Unknown powershell.exe"):
                    operation(self.ctx)
                self.assertEqual(snapshot(self.root), before)
                self.run.assert_not_called()

    def test_recheck_preflight_before_touching_registry(self):
        apply = self.fix.preflight(self.ctx, "install")
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"foreign")
        with self.assertRaisesRegex(RuntimeError, "Target changed"):
            apply()
        self.assertEqual(self.target.read_bytes(), b"foreign")
        self.assertFalse(self.record.exists())
        self.run.assert_not_called()

    def test_rollback_after_set_fails_before_or_after_write(self):
        for written in (False, True):

            def fail_set(*args, written=written):
                if written:
                    wine.set_override(*args)
                raise RuntimeError("set failed")

            with self.subTest(written=written), patch.object(fix, "set_override", fail_set):
                with self.assertRaisesRegex(RuntimeError, "set failed"):
                    self.fix.install(self.ctx)
                self.assertIsNone(self.live)
                self.assertFalse(self.target.exists())
                self.assertFalse(self.record.exists())

    def test_failed_verification_rolls_back_to_builtin(self):
        self.live = "builtin"
        # The first read after the write is stale. The rollback rechecks live Wine.
        with (
            patch.object(
                fix, "get_override", side_effect=["builtin", "builtin", "native", "builtin"]
            ),
            self.assertRaisesRegex(RuntimeError, "verification failed"),
        ):
            self.fix.install(self.ctx)
        self.assertEqual(self.live, "builtin")
        self.assertFalse(self.target.exists())
        self.assertFalse(self.record.exists())

    def test_failed_rollback_preserves_recovery_record(self):
        with (
            patch.object(fix, "get_override", side_effect=[None, None, "native"]),
            patch.object(fix, "delete_override", side_effect=RuntimeError("restore failed")),
            self.assertRaisesRegex(RuntimeError, "restore failed"),
        ):
            self.fix.install(self.ctx)
        self.assertFalse(self.target.exists())
        record = json.loads(self.record.read_bytes())
        self.assertIsNone(record["previous_override"])
        self.assertEqual(record["sha256"], digest(BINARY))
        self.assertEqual(self.live, "native")
        self.fix.uninstall(self.ctx)
        self.assertIsNone(self.live)
        self.assertFalse(self.record.exists())

    def test_failed_file_rollback_preserves_recovery_record(self):
        with (
            patch.object(fix, "set_override", side_effect=RuntimeError("set failed")),
            patch.object(fix, "remove_verified", side_effect=OSError("removal failed")) as remove,
            self.assertRaisesRegex(OSError, "removal failed"),
        ):
            self.fix.install(self.ctx)
        remove.assert_called_once_with(self.target, digest(BINARY))
        self.assertEqual(self.target.read_bytes(), BINARY)
        self.assertEqual(json.loads(self.record.read_bytes())["sha256"], digest(BINARY))
        self.assertIsNone(self.live)
        self.fix.install(self.ctx)
        self.assert_status("installed")

    def test_uninstall_uses_installed_binary_to_restore_override(self):
        for previous, restore in (
            (None, ["--delete-override"]),
            ("builtin", ["--set-override", "builtin"]),
        ):
            with self.subTest(previous=previous):
                self.live = previous
                self.shim.write_bytes(BINARY)
                self.fix.install(self.ctx)
                self.assertEqual(
                    json.loads(self.record.read_bytes())["previous_override"], previous
                )
                self.shim.unlink()
                self.run.reset_mock()
                self.fix.uninstall(self.ctx)
                self.assertEqual(
                    [c.args[0][1:] for c in self.run.call_args_list],
                    [
                        [str(self.target), "--get-override"],
                        [str(self.target), *restore],
                        [str(self.target), "--get-override"],
                    ],
                )
                self.assertEqual(self.live, previous)
                self.assertFalse(self.target.exists())
                self.assertFalse(self.record.exists())
                self.assert_status("stock")
                self.fix.uninstall(self.ctx)
                self.run.assert_not_called()
                self.build.assert_not_called()

    def test_uninstall_refuses_external_override_change(self):
        self.fix.install(self.ctx)
        self.shim.unlink()
        for changed in (None, "builtin"):
            with self.subTest(changed=changed):
                self.live = changed
                before = snapshot(self.root)
                with self.assertRaisesRegex(RuntimeError, "Wine override changed"):
                    self.fix.uninstall(self.ctx)
                self.assertEqual(self.live, changed)
                self.assertEqual(snapshot(self.root), before)

    def test_uninstall_keeps_files_if_restore_cannot_be_verified(self):
        self.fix.install(self.ctx)
        before = snapshot(self.root)
        with (
            patch.object(fix, "delete_override"),
            self.assertRaisesRegex(RuntimeError, "override restore failed"),
        ):
            self.fix.uninstall(self.ctx)
        self.assertEqual(snapshot(self.root), before)


class WineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prefix = self.root / "pfx"
        proton_prefix(self.prefix)
        self.files = self.root / "Proton/files"
        self.loader = self.files / "lib/wine/i386-unix/wine64"
        self.binary = self.root / "powershell.exe"

    def test_saved_override_only_matches_exact_value_in_correct_section(self):
        registry = self.prefix / "user.reg"
        registry.unlink()
        self.assertIsNone(wine.saved_override(self.prefix))
        registry.write_bytes(b'\xff\n"powershell.exe"="wrong"\n')
        with registry.open("a") as stream:
            stream.write(f'  {OVERRIDES.upper()}\n#time=42\n"powershell"="wrong"\n')
            stream.write(' "powershell.exe.bak"="wrong"\n"powershell.exe"\n')
            stream.write('   "PoWeRsHeLl.ExE"  =  "native,builtin"  \n')
        self.assertEqual(wine.saved_override(self.prefix), '"native,builtin"')
        registry.write_text(f'{OVERRIDES}\n  [Other]\n"powershell.exe"="native"\n')
        self.assertIsNone(wine.saved_override(self.prefix))
        registry.write_text(f'{OVERRIDES}\n"powershell.exe"=""\n')
        self.assertEqual(wine.saved_override(self.prefix), '""')

    def test_resolve_proton_from_original_powershell_link_in_priority_order(self):
        original = self.prefix / fix.TARGET.parent / "WindowsPowerShell/v1.0/powershell.exe"
        original.parent.mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, "original PowerShell link"):
            wine.wine_context(self.prefix)
        original.symlink_to(executable(self.files / "lib/wine/x86_64-windows/powershell.exe"))
        with self.assertRaisesRegex(RuntimeError, "Cannot find Proton"):
            wine.wine_context(self.prefix)
        for path in (self.files / "bin/wine", self.files / "bin/wine64", self.loader):
            with self.subTest(path=path):
                executable(path)
                self.assertEqual(wine.wine_context(self.prefix)[0], path)
        self.loader.chmod(0o644)
        self.assertEqual(wine.wine_context(self.prefix)[0], self.files / "bin/wine64")

    def test_explicit_wine_and_clean_environment(self):
        alias = self.root / "alias"
        alias.symlink_to(self.prefix)
        remove = ("WINESERVERSOCKET", "WINELOADERNOEXEC", "WINEPRELOADRESERVE", "LD_PRELOAD")
        inherited = dict.fromkeys(remove, "stale") | {"WINEPREFIX": "wrong", "WINEDEBUG": "all"}
        with patch.dict(os.environ, inherited, clear=True):
            loader, env = wine.wine_context(alias, executable(self.loader))
            self.assertEqual(loader, self.loader)
            self.assertEqual(
                env, {"WINEPREFIX": str(self.prefix), "WINEFSYNC": "1", "WINEDEBUG": "-all"}
            )
            self.assertEqual(dict(os.environ), inherited)
            os.environ["WINEFSYNC"] = "0"
            self.assertEqual(wine.wine_context(alias, self.loader)[1]["WINEFSYNC"], "0")

    def test_invalid_explicit_wine_does_not_fall_back(self):
        with self.assertRaises(FileNotFoundError) as missing:
            wine.wine_context(self.prefix, self.loader)
        self.assertEqual(missing.exception.errno, errno.ENOENT)
        executable(self.loader).chmod(0o644)
        with self.assertRaises(PermissionError) as denied:
            wine.wine_context(self.prefix, self.loader)
        self.assertEqual(denied.exception.errno, errno.EACCES)

    def test_flush_prefers_sibling_then_proton_bin_only_for_i386_unix(self):
        env = {"WINEPREFIX": str(self.prefix)}
        with patch.object(wine, "_run") as run:
            wine.flush_wineserver(self.loader, env)
            fallback = executable(self.files / "bin/wineserver")
            wine.flush_wineserver(self.files / "lib/wine/other/wine", env)
            run.assert_not_called()
            wine.flush_wineserver(self.loader, env)
            run.assert_called_once_with([str(fallback), "-w"], env)
            sibling = executable(self.loader.with_name("wineserver"))
            run.reset_mock()
            wine.flush_wineserver(self.loader, env)
            run.assert_called_once_with([str(sibling), "-w"], env)
            sibling.chmod(0o644)
            run.reset_mock()
            wine.flush_wineserver(self.loader, env)
            run.assert_not_called()

    def test_native_override_scoped_to_registry_calls_only(self):
        server = executable(self.loader.with_name("wineserver"))
        command = [str(self.loader), str(self.binary)]
        for existing in ("", "other=b;foo=n"):
            env = {"WINEDLLOVERRIDES": existing} if existing else {}
            original = env.copy()
            native = {"WINEDLLOVERRIDES": (existing + ";" if existing else "") + "powershell.exe=n"}
            with (
                self.subTest(existing=existing),
                patch.object(wine, "_run", return_value="VALUE:native") as run,
            ):
                self.assertEqual(wine.get_override(self.loader, env, self.binary), "native")
                wine.set_override(self.loader, env, self.binary, "builtin")
                wine.delete_override(self.loader, env, self.binary)
                self.assertEqual(env, original)
                self.assertEqual(
                    run.call_args_list,
                    [
                        call([*command, "--get-override"], native),
                        call([*command, "--set-override", "builtin"], native),
                        call([str(server), "-w"], original),
                        call([*command, "--delete-override"], native),
                        call([str(server), "-w"], original),
                    ],
                )

    def test_live_override_response_validation(self):
        with patch.object(wine, "_run") as run:
            run.return_value = "MISSING"
            self.assertIsNone(wine.get_override(self.loader, {}, self.binary))
            run.return_value = "VALUE:"
            self.assertEqual(wine.get_override(self.loader, {}, self.binary), "")
            for response in ("", "native", "VALUE:native\nVALUE:builtin"):
                run.return_value = response
                with (
                    self.subTest(response=response),
                    self.assertRaisesRegex(RuntimeError, "Unexpected"),
                ):
                    wine.get_override(self.loader, {}, self.binary)

    def test_registry_command_reports_process_errors(self):
        with patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 1, stderr="failure\n")
            with self.assertRaisesRegex(RuntimeError, "Wine command failed.*failure"):
                wine.get_override(self.loader, {}, self.binary)
            run.side_effect = subprocess.TimeoutExpired("wine", 30)
            with self.assertRaisesRegex(RuntimeError, "Could not run"):
                wine.get_override(self.loader, {}, self.binary)
