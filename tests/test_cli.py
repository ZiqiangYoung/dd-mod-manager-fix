import errno
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src import cli
from src.core import ROOT, Context, state_lock, write_atomic
from src.fixes.fd_range import FdRangeFix
from src.fixes.fd_range import fix as fd
from src.fixes.powershell_shim import fix as shim
from src.fixes.workshop_ready import WorkshopReadyFix, builds
from src.fixes.workshop_ready import fix as workshop
from tests.fixtures import (
    executable,
    manager,
    proton_prefix,
    snapshot,
    synthetic_game,
    synthetic_workshop,
)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.game = self.root / "test game"
        self.game.mkdir()
        self.exe = self.game / fd.NAME
        self.exe.write_bytes(manager())
        self.prefix = self.root / "测试 pfx"
        proton_prefix(self.prefix)
        self.state = self.root / "state"
        self.paths = [
            "--game-dir",
            str(self.game),
            "--prefix",
            str(self.prefix),
            "--state-dir",
            str(self.state),
        ]

    def command(self, *args, code=0):
        result = subprocess.run(
            [ROOT / "dd-mod-manager-fix", *args],
            cwd=self.root,
            env={
                **os.environ,
                "HOME": str(self.root),
                "COLUMNS": "200",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            text=True,
            capture_output=True,
            timeout=10,
        )
        output = result.stdout + result.stderr
        self.assertNotIn("Traceback", output)
        self.assertEqual(result.returncode, code, output)
        if not code:
            self.assertEqual(result.stderr, "")
        return result

    def test_help_and_version(self):
        help_text = self.command("--help").stdout
        for token in (
            "dd-mod-manager-fix",
            "status",
            "install",
            "uninstall",
            "--version",
            "--only",
            "fd-range",
            "powershell-shim",
            "workshop-ready",
            "--wine",
            "--prefix",
            "--game-dir",
            "--state-dir",
            str(self.root / ".local/share/dd-mod-manager-fix"),
        ):
            self.assertIn(token, help_text)
        self.assertEqual(self.command("--version").stdout.strip(), "dd-mod-manager-fix 0.3.0")

    def test_default_status_and_repeatable_only_from_other_directory(self):
        # The real process has production hashes, so the synthetic manager is unknown.
        result = self.command(*self.paths).stdout
        self.assertIn(f"[fd-range] unknown\n  target: {self.exe}", result)
        self.assertIn(f"[powershell-shim] stock\n  target: {self.prefix / shim.TARGET}", result)
        self.assertIn(f"[workshop-ready] stock\n  target: {self.prefix / workshop.ACTIVE}", result)
        self.assertEqual(self.command("status", *self.paths).stdout, result)
        self.assertEqual(
            self.command(
                *self.paths,
                "--only",
                "workshop-ready",
                "--only",
                "powershell-shim",
                "--only",
                "fd-range",
                "--only",
                "fd-range",
            ).stdout,
            result,
        )
        self.assertFalse(self.state.exists())

    def test_only_does_not_inspect_unselected_fixes(self):
        for selected in ("fd-range", "powershell-shim", "workshop-ready"):
            with self.subTest(selected=selected):
                result = self.command("--only", selected, *self.paths).stdout
                self.assertIn(f"[{selected}]", result)
                self.assertEqual(result.count("  target: "), 1)
        self.exe.unlink()
        self.command("--only", "powershell-shim", *self.paths)
        self.command("--only", "unknown", code=2)

    def test_status_reports_second_fix_after_missing_manager(self):
        self.exe.unlink()
        result = self.command(*self.paths, code=errno.ENOENT)
        self.assertIn("[fd-range]", result.stderr)
        self.assertIn("No manager found", result.stderr)
        self.assertIn("[powershell-shim] stock", result.stdout)
        self.assertFalse(self.state.exists())

    def test_status_continues_after_permission_error_on_first_fix(self):
        denied = PermissionError(errno.EACCES, "Permission denied", str(self.exe))
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.object(fd, "hash_file", side_effect=denied),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            self.assertEqual(cli.main(self.paths), errno.EACCES)
        self.assertIn("[fd-range]", err.getvalue())
        self.assertIn(str(self.exe), err.getvalue())
        self.assertIn("[powershell-shim] stock", out.getvalue())
        self.assertFalse(self.state.exists())

    def test_status_reports_first_fix_when_prefix_missing(self):
        (self.prefix / "system.reg").unlink()
        result = self.command("status", *self.paths, code=errno.ENOENT)
        self.assertIn("[fd-range] unknown", result.stdout)
        self.assertIn("[powershell-shim]", result.stderr)
        self.assertIn("Proton prefix not found", result.stderr)

    def test_status_reports_eacces_for_unreadable_registry(self):
        registry = self.prefix / "user.reg"
        registry.chmod(0)
        if os.access(registry, os.R_OK):
            # Root can bypass mode bits. Inject the same error at the read boundary.
            denied = PermissionError(errno.EACCES, "Permission denied", str(registry))
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(shim, "saved_override", side_effect=denied),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                self.assertEqual(cli.main(self.paths), errno.EACCES)
            stdout, stderr = out.getvalue(), err.getvalue()
        else:
            result = self.command(*self.paths, code=errno.EACCES)
            stdout, stderr = result.stdout, result.stderr
        self.assertIn("[fd-range] unknown", stdout)
        self.assertIn("[powershell-shim]", stderr)
        self.assertIn("user.reg", stderr)
        self.assertNotIn("Traceback", stderr)
        self.assertFalse(self.state.exists())

    def test_first_errno_wins_when_multiple_status_checks_fail(self):
        self.exe.unlink()
        err = io.StringIO()
        with (
            patch.object(
                shim, "saved_override", side_effect=PermissionError(errno.EACCES, "denied")
            ),
            redirect_stderr(err),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(cli.main(self.paths), errno.ENOENT)
        self.assertIn("[fd-range]", err.getvalue())
        self.assertIn("[powershell-shim]", err.getvalue())

    def test_foreign_manager_errors_are_concise(self):
        for action in ("install", "uninstall"):
            with self.subTest(action=action):
                result = self.command(action, *self.paths, code=1)
                self.assertIn("Unknown manager version", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(self.exe.read_bytes(), manager())


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = Context(self.root / "game", self.root / "prefix", self.root / "state")
        self.enterContext(synthetic_game(self.ctx.game, self.root / "probe.dll"))
        proton_prefix(self.ctx.prefix)
        target = self.ctx.prefix / shim.TARGET
        target.parent.mkdir(parents=True)
        target.write_bytes(b"foreign")
        # Include the shared lock in the snapshot even for the first install.
        with state_lock(self.ctx.state):
            pass

    def assert_preflight_failure(self, action):
        before = snapshot(self.root)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = cli.main(
                [
                    action,
                    "--game-dir",
                    str(self.ctx.game),
                    "--prefix",
                    str(self.ctx.prefix),
                    "--state-dir",
                    str(self.ctx.state),
                ]
            )
        self.assertEqual(result, 1)
        self.assertIn("Unknown powershell.exe", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(snapshot(self.root), before)

    def test_install_second_preflight_fails_before_backup_or_patch(self):
        self.assert_preflight_failure("install")
        self.assertFalse((self.ctx.state / fd.RECORD).exists())
        self.assertFalse(fd.backup_path(self.ctx.state).exists())
        self.assertFalse((self.ctx.game / fd.DLL).exists())

    def test_uninstall_second_preflight_fails_before_restore(self):
        fix = FdRangeFix()
        fix.install(self.ctx)
        self.assert_preflight_failure("uninstall")
        self.assertEqual(fix.status(self.ctx).state, "installed")


class WorkshopBatchTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = Context(
            root / "game", root / "prefix", root / "state", executable(root / "wine")
        )
        proton_prefix(self.ctx.prefix)
        self.enterContext(synthetic_game(self.ctx.game, root / "probe.dll"))
        self.enterContext(synthetic_workshop(self.ctx.game, root / "runtime.dll"))
        binary = root / "shim.exe"
        binary.write_bytes(b"MZ" + "dd-mod-manager-fix powershell-shim 0.3.0".encode("utf-16-le"))
        self.enterContext(patch.object(shim, "SHIM", binary))
        self.enterContext(patch.object(shim, "require_idle"))
        self.enterContext(patch.object(shim, "get_override", side_effect=self.get_override))
        self.enterContext(patch.object(shim, "set_override", side_effect=self.set_override))
        self.enterContext(patch.object(shim, "delete_override", side_effect=self.set_override))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def get_override(self, *args):
        value = shim.saved_override(self.ctx.prefix)
        return value.strip('"') if value else None

    def set_override(self, wine, env, binary, value=None):
        contents = (
            r"[Software\\Wine\\DllOverrides]" + f'\n"powershell.exe"="{value}"\n' if value else ""
        )
        (self.ctx.prefix / "user.reg").write_text(contents)

    def test_default_order_and_uninstall_after_game_update(self):
        ctx = self.ctx
        with self.assertRaisesRegex(RuntimeError, "powershell-shim"):
            cli.manage("install", ctx, ["workshop-ready"])
        cli.manage("install", ctx)
        self.assertEqual(WorkshopReadyFix().status(ctx).state, "installed")
        self.assertEqual(
            (ctx.prefix / workshop.ACTIVE).read_bytes(),
            rb'{"version":1,"dll":"v1\\ddfix_workshop_ready.dll"}',
        )
        with self.assertRaisesRegex(RuntimeError, "workshop-ready"):
            cli.manage("uninstall", ctx, ["powershell-shim"])
        (ctx.game / builds.SDL).write_bytes(b"updated")
        workshop.RUNTIME.unlink()
        shim.SHIM.unlink()
        before = snapshot(ctx.game / builds.EXE.parent)
        self.assertEqual(WorkshopReadyFix().status(ctx).state, "unknown")
        cli.manage("uninstall", ctx)
        self.assertEqual(snapshot(ctx.game / builds.EXE.parent), before)
        self.assertFalse((ctx.prefix / workshop.ROOT).exists())
        self.assertFalse((ctx.state / workshop.RECORD).exists())
        names = [line.split()[0] for line in self.output.getvalue().splitlines()]
        order = ["[fd-range]", "[powershell-shim]", "[workshop-ready]"]
        self.assertEqual(names, order + order[::-1])

    def test_unsupported_game_stops_all_changes_at_preflight(self):
        ctx = self.ctx
        (ctx.game / builds.EXE).write_bytes(b"unknown")
        before = snapshot(ctx.game), snapshot(ctx.prefix)
        with self.assertRaisesRegex(RuntimeError, "Unsupported"):
            cli.manage("install", ctx)
        self.assertEqual(before, (snapshot(ctx.game), snapshot(ctx.prefix)))
        self.assertEqual(list(ctx.state.iterdir()), [ctx.state / "install.lock"])

    def test_failed_activation_rolls_back_only_workshop(self):
        ctx = self.ctx

        def fail(path, *args, **kwargs):
            write_atomic(path, *args, **kwargs)
            if path == ctx.prefix / workshop.ACTIVE:
                raise OSError("after activation")

        before = snapshot(ctx.game)
        with (
            patch.object(workshop, "write_atomic", fail),
            self.assertRaisesRegex(OSError, "after activation"),
        ):
            cli.manage("install", ctx, ["workshop-ready", "powershell-shim"])
        self.assertEqual(before, snapshot(ctx.game))
        self.assertFalse((ctx.prefix / workshop.ROOT).exists())
        self.assertFalse((ctx.state / workshop.RECORD).exists())
        self.assertEqual(shim.PowerShellShimFix().status(ctx).state, "installed")
