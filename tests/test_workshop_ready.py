"""Workshop selector, prefix ownership, recovery and launch-bridge dependency."""

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src import cli
from src.core import Context, digest, remove_verified, state_lock, write_atomic
from src.fixes.powershell_shim import fix as shim
from src.fixes.workshop_ready import WorkshopReadyFix, builds, fix
from tests.fixtures import proton_prefix, recorded_shim, snapshot, synthetic_workshop

SHIM = b"MZ" + "dd-mod-manager-fix powershell-shim 0.3.0".encode("utf-16-le")
SELECTOR = rb'{"version":1,"dll":"v1\\ddfix_workshop_ready.dll"}'


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = Context(self.root / "游戏", self.root / "test pfx", self.root / "state")
        self.gate = WorkshopReadyFix()
        self.prefix = self.ctx.prefix
        self.active = self.prefix / fix.ACTIVE
        self.dll = self.prefix / fix.DLL
        self.record = self.ctx.state / fix.RECORD
        self.runtime = self.root / "build" / fix.DLL.name
        self.runtime.parent.mkdir()
        self.enterContext(synthetic_workshop(self.ctx.game, self.runtime))
        proton_prefix(self.prefix)
        recorded_shim(self.ctx, SHIM)
        with state_lock(self.ctx.state):
            pass
        self.enterContext(
            patch.object(subprocess, "run", side_effect=AssertionError("Unexpected subprocess"))
        )

    def status(self, state):
        before = snapshot(self.root)
        with patch.object(fix, "require_idle") as idle:
            report = self.gate.status(self.ctx)
        idle.assert_not_called()
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(
            (report.fix_id, report.state, report.target), ("workshop-ready", state, self.active)
        )
        return dict(report.details)

    def refused(self, *actions):
        before = snapshot(self.root)
        for action in actions:
            with self.assertRaises((ValueError, RuntimeError)):
                getattr(self.gate, action)(self.ctx)
            self.assertEqual(snapshot(self.root), before)

    def test_lifecycle_read_only_status_and_no_build_for_removal(self):
        game = snapshot(self.ctx.game)
        details = self.status("stock")
        self.assertEqual(details["Steam Win64 build"], "27064903")
        self.assertEqual(details["powershell-shim 0.3.0"], "compatible")
        self.assertEqual(details["DLL SHA-256"], "missing")
        self.assertIn("Stock", self.gate.uninstall(self.ctx))
        data = self.runtime.read_bytes()
        self.gate.install(self.ctx)
        self.assertEqual(self.active.read_bytes(), SELECTOR)
        self.assertEqual(self.dll.read_bytes(), data)
        self.assertEqual(
            json.loads(self.record.read_bytes()),
            {
                "prefix": str(self.prefix),
                "target": str(self.dll),
                "build": "27064903",
                "dll": digest(data),
                "active": digest(SELECTOR),
            },
        )
        before = snapshot(self.root)
        self.assertIn("Already installed", self.gate.install(self.ctx))
        self.assertEqual(snapshot(self.root), before)
        self.runtime.unlink()
        self.runtime.parent.rmdir()
        details = self.status("installed")
        self.assertEqual(details["DLL SHA-256"], digest(data))
        self.assertEqual(details["active.json SHA-256"], digest(SELECTOR))
        with patch.object(fix, "remove_verified", wraps=remove_verified) as remove:
            self.gate.uninstall(self.ctx)
        self.assertEqual(
            [c.args[0] for c in remove.call_args_list], [self.active, self.dll, self.record]
        )
        self.assertFalse((self.prefix / fix.ROOT.parent).exists())
        self.status("stock")
        self.assertEqual(snapshot(self.ctx.game), game)

    def test_missing_or_updated_game_blocks_install_but_allows_removal(self):
        for name in (builds.EXE, builds.SDL):
            path = self.ctx.game / name
            data = path.read_bytes()
            for update in (None, b"new release"):
                with self.subTest(name=name, update=update):
                    self.gate.install(self.ctx)
                    if update is None:
                        path.unlink()
                    else:
                        path.write_bytes(update)
                    before = snapshot(self.ctx.game)
                    details = self.status("unknown")
                    self.assertEqual(details["Steam Win64 build"], "unsupported")
                    self.assertEqual(
                        details[f"{name.name} SHA-256"], digest(update) if update else "missing"
                    )
                    self.refused("install")
                    self.gate.uninstall(self.ctx)
                    self.status("stock")
                    self.refused("install")
                    self.assertEqual(snapshot(self.ctx.game), before)
                    path.write_bytes(data)

    def test_missing_managed_files_are_recoverable_only_via_uninstall(self):
        for missing in ((self.dll,), (self.active,), (self.active, self.dll)):
            with self.subTest(missing=missing):
                self.gate.install(self.ctx)
                for path in missing:
                    path.unlink()
                self.status("unknown")
                self.refused("install")
                self.gate.uninstall(self.ctx)
                self.status("stock")
                self.assertFalse(self.record.exists())

    def test_modified_and_unrecorded_files_never_overwritten_or_removed(self):
        self.gate.install(self.ctx)
        for path in (self.active, self.dll):
            with self.subTest(path=path):
                data = path.read_bytes()
                path.write_bytes(data + b" ")
                self.assertIn(path.name, self.status("unknown")["Problem"])
                self.refused("install", "uninstall")
                path.write_bytes(data)
        self.record.unlink()
        self.status("unknown")
        self.refused("install", "uninstall")

    def test_corrupt_or_foreign_record(self):
        self.gate.install(self.ctx)
        record = json.loads(self.record.read_bytes())
        cases = [b"{", b"null", b"{}", b"\xff"]
        for key, value in (
            ("build", 1),
            ("dll", "bad"),
            ("active", "a" * 64),
            ("target", "elsewhere"),
            ("prefix", "/other"),
            ("extra", 1),
        ):
            cases.append(json.dumps(record | {key: value}).encode())
        for data in cases:
            with self.subTest(data=data):
                self.record.write_bytes(data)
                self.assertIn("Problem", self.status("unknown"))
                self.refused("install", "uninstall")

    def test_incompatible_shim_or_override_preserves_recovery(self):
        for version in ("0.2.0", "0.3.01"):
            with self.subTest(version=version):
                self.gate.install(self.ctx)
                old = b"MZ" + f"dd-mod-manager-fix powershell-shim {version}".encode("utf-16-le")
                recorded_shim(self.ctx, old)
                self.assertIn("incompatible", self.status("unknown")["powershell-shim 0.3.0"])
                self.refused("install")
                self.gate.uninstall(self.ctx)
                self.refused("install")
                recorded_shim(self.ctx, SHIM)
        self.gate.install(self.ctx)
        for path in (
            self.prefix / "user.reg",
            self.ctx.state / shim.RECORD,
            self.prefix / shim.TARGET,
        ):
            with self.subTest(path=path):
                path.unlink()
                self.status("unknown")
                self.refused("install")
                recorded_shim(self.ctx, SHIM)
                self.status("installed")

    def test_reject_symlinks_and_non_regular_files(self):
        self.gate.install(self.ctx)
        for path in (self.dll, self.active, self.record, self.dll.parent, self.active.parent):
            with self.subTest(path=path):
                saved = path.rename(self.root / "saved")
                path.symlink_to(saved)
                self.assertIn("symlink", self.status("unknown")["Problem"])
                self.refused("install", "uninstall")
                path.unlink()
                if saved.is_file():
                    path.mkdir()
                    self.assertIn("non-regular", self.status("unknown")["Problem"])
                    self.refused("install", "uninstall")
                    path.rmdir()
                saved.rename(path)
        self.status("installed")

    def test_state_and_runtime_must_be_outside_game(self):
        before = snapshot(self.root)
        for parent in (self.ctx.game, self.prefix):
            with self.assertRaisesRegex(RuntimeError, "state directory"):
                self.gate.install(replace(self.ctx, state=parent / "state"))
        with self.assertRaisesRegex(RuntimeError, "outside the game"):
            self.gate.install(replace(self.ctx, game=self.prefix))
        self.assertEqual(snapshot(self.root), before)

    def test_upgrade_requires_removal_and_unrelated_files_survive(self):
        self.gate.install(self.ctx)
        other = self.dll.with_name("other.dll")
        other.write_bytes(b"foreign")
        self.runtime.write_bytes(self.runtime.read_bytes() + b"upgrade")
        self.status("installed")
        with self.assertRaisesRegex(RuntimeError, "Uninstall"):
            self.gate.install(self.ctx)
        self.gate.uninstall(self.ctx)
        self.assertEqual(other.read_bytes(), b"foreign")
        self.gate.install(self.ctx)
        self.assertEqual(self.dll.read_bytes(), self.runtime.read_bytes())
        self.status("installed")

    def test_runtime_requires_pe_export_and_protocol_marker(self):
        data = self.runtime.read_bytes()
        for invalid in (data[2:], b"MZSDL_DYNAPI_entry\0", data.replace(b"entry", b"other")):
            with self.subTest(invalid=invalid):
                self.runtime.write_bytes(invalid)
                with self.assertRaisesRegex(RuntimeError, "Invalid workshop-ready DLL"):
                    self.gate.install(self.ctx)
                self.status("stock")

    def test_failure_before_or_after_each_atomic_replace_rolls_back(self):
        order = [self.record, self.dll, self.active]
        game = snapshot(self.ctx.game)
        for index, target in enumerate(order):
            for after in (False, True):
                attempts = []

                def fail(path, *args, target=target, after=after, attempts=attempts, **kwargs):
                    attempts.append(path)
                    if path != target or after:
                        write_atomic(path, *args, **kwargs)
                    if path == target:
                        raise OSError("injected write failure")

                with (
                    self.subTest(target=target, after=after),
                    patch.object(fix, "write_atomic", fail),
                    self.assertRaisesRegex(OSError, "injected"),
                ):
                    self.gate.install(self.ctx)
                self.assertEqual(attempts, order[: index + 1])
                self.assertFalse((self.prefix / fix.ROOT.parent).exists())
                self.assertFalse(self.record.exists())
                self.assertEqual(snapshot(self.ctx.game), game)
                self.status("stock")

    def test_rollback_preserves_foreign_replacement_and_recovery_record(self):
        def replace_during_activation(path, *args, **kwargs):
            write_atomic(path, *args, **kwargs)
            if path == self.active:
                self.dll.write_bytes(b"unowned")

        with (
            patch.object(fix, "write_atomic", replace_during_activation),
            self.assertRaisesRegex(RuntimeError, "changed before removal"),
        ):
            self.gate.install(self.ctx)
        self.assertEqual(self.dll.read_bytes(), b"unowned")
        self.assertFalse(self.active.exists())
        self.assertTrue(self.record.exists())
        self.status("unknown")
        self.refused("uninstall")
        self.dll.unlink()
        self.gate.uninstall(self.ctx)
        self.status("stock")

    def test_interrupted_uninstall_can_resume(self):
        self.gate.install(self.ctx)

        def interrupt(path, expected):
            if path == self.dll:
                raise OSError("busy")
            remove_verified(path, expected)

        with (
            patch.object(fix, "remove_verified", interrupt),
            self.assertRaisesRegex(OSError, "busy"),
        ):
            self.gate.uninstall(self.ctx)
        self.assertFalse(self.active.exists())
        self.assertTrue(self.record.exists() and self.dll.exists())
        self.status("unknown")
        self.gate.uninstall(self.ctx)
        self.status("stock")

    def test_recheck_dependencies_and_idle_before_publish(self):
        for path in (
            self.runtime,
            self.ctx.game / builds.EXE,
            self.prefix / shim.TARGET,
            self.record,
        ):
            with self.subTest(path=path), state_lock(self.ctx.state):
                apply = self.gate.preflight(self.ctx, "install")
                data = path.read_bytes() if path.exists() else None
                path.write_bytes(b"changed")
                before = snapshot(self.root)
                with self.assertRaises(RuntimeError):
                    apply()
                self.assertEqual(snapshot(self.root), before)
                if data is None:
                    path.unlink()
                else:
                    path.write_bytes(data)
        with state_lock(self.ctx.state):
            apply = self.gate.preflight(self.ctx, "install")
            with (
                patch.object(fix, "require_idle", side_effect=RuntimeError("busy")),
                self.assertRaisesRegex(RuntimeError, "busy"),
            ):
                apply()
        self.status("stock")

    def test_recheck_files_before_deactivation(self):
        self.gate.install(self.ctx)
        with state_lock(self.ctx.state):
            apply = self.gate.preflight(self.ctx, "uninstall")
            self.dll.write_bytes(b"replaced")
            before = snapshot(self.root)
            with self.assertRaisesRegex(RuntimeError, "changed after preflight"):
                apply()
            self.assertEqual(snapshot(self.root), before)

    def test_cli_only_dependency_errors(self):
        args = [
            "--prefix",
            str(self.prefix),
            "--state-dir",
            str(self.ctx.state),
            "--game-dir",
            str(self.ctx.game),
        ]
        (self.ctx.state / shim.RECORD).unlink()
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["install", "--only", "workshop-ready", *args]), 1)
        self.assertIn("Install or upgrade powershell-shim", err.getvalue())
        recorded_shim(self.ctx, SHIM)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["install", "--only", "workshop-ready", *args]), 0)
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["uninstall", "--only", "powershell-shim", *args]), 1)
        self.assertIn("Uninstall workshop-ready", err.getvalue())
        self.status("installed")

    def test_matching_one_file_from_each_build_is_not_a_supported_pair(self):
        self.gate.install(self.ctx)
        new_sdl = b"different SDL"
        with patch.dict(builds.SUPPORTED, {(digest(b"other game"), digest(new_sdl)): "27064904"}):
            (self.ctx.game / builds.SDL).write_bytes(new_sdl)
            self.assertEqual(self.status("unknown")["Steam Win64 build"], "unsupported")
            self.refused("install")
            self.gate.uninstall(self.ctx)
            self.refused("install")

    def test_batch_preflight_validates_candidate_then_requires_installed_shim(self):
        candidate = self.root / "candidate.exe"
        batch = replace(self.ctx, batch=frozenset(("powershell-shim", "workshop-ready")))
        (self.ctx.state / shim.RECORD).unlink()
        (self.prefix / shim.TARGET).unlink()
        with patch.object(shim, "SHIM", candidate), state_lock(self.ctx.state):
            candidate.write_bytes(b"MZ" + shim.MARKER + " 0.2.0".encode("utf-16-le"))
            with self.assertRaisesRegex(RuntimeError, "Install or upgrade powershell-shim"):
                self.gate.preflight(batch, "install")
            candidate.write_bytes(SHIM)
            apply = self.gate.preflight(batch, "install")
            with self.assertRaisesRegex(RuntimeError, "Install or upgrade powershell-shim"):
                apply()
            self.status("stock")
            recorded_shim(self.ctx, SHIM)
            apply()
            self.status("installed")
