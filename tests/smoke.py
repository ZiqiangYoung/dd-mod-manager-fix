#!/usr/bin/env python3
"""Exercise built fixes against disposable installations."""

import argparse
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.cli import main, manage
from src.core import GAME, STATE, Context, check, hash_file
from src.fixes.fd_range import FdRangeFix, fix, pck
from src.fixes.powershell_shim import fix as shim
from src.fixes.workshop_ready import WorkshopReadyFix, builds
from src.fixes.workshop_ready import fix as workshop
from tests.fixtures import proton_prefix, recorded_shim, snapshot


def run(original: Path, game: Path = GAME) -> None:
    check(hash_file(original) == pck.ORIGINAL, f"Expected stock DD1 MM 0.9.22: {original}")
    with tempfile.TemporaryDirectory(prefix="ddfix-smoke.") as tmp:
        folder = Path(tmp) / "game"
        state = Path(tmp) / "backup"
        (folder / fix.HELPER).parent.mkdir(parents=True)
        for name in (fix.HELPER, fix.API):
            shutil.copyfile(game / name, folder / name)
        exe = folder / fix.NAME
        shutil.copy2(original, exe)
        before = stat.S_IMODE(exe.stat().st_mode)

        ctx = Context(folder, Path(tmp) / "unused", state)
        fd = FdRangeFix()
        check(fd.status(ctx).state == "stock", "Expected stock manager")
        manage("install", ctx, only=[fd.id])
        first = hash_file(exe)
        check(hash_file(fix.backup_path(state)) == pck.ORIGINAL, "Incorrect backup")
        manage("install", ctx, only=[fd.id])
        check(first == hash_file(exe), "Repeated install changed the manager")
        check(fd.status(ctx).state == "installed", "Expected installed status")
        manage("uninstall", ctx, only=[fd.id])
        check(hash_file(exe) == pck.ORIGINAL, "Original manager was not restored")
        check(not (folder / fix.DLL).exists(), "DLL left behind")
        check(stat.S_IMODE(exe.stat().st_mode) == before, "Original file mode was not restored")
        manage("install", ctx, only=[fd.id])
        check(hash_file(exe) == first, "Reinstall generated different manager bytes")

        exe.write_bytes(b"new build")
        for action in ("install", "uninstall"):
            try:
                manage(action, ctx, only=[fd.id])
            except RuntimeError as exc:
                check("Unknown manager version" in str(exc), f"Unexpected failure: {exc}")
            else:
                raise AssertionError("Accepted an unknown version")
            check(exe.read_bytes() == b"new build", "Overwrote an unknown version")
        print("PASS install, idempotence, restore, reinstall and foreign build checks")


def run_workshop() -> None:
    with tempfile.TemporaryDirectory(prefix="ddfix-smoke.") as tmp:
        root = Path(tmp)
        ctx = Context(root / "game", root / "prefix", root / "state")
        proton_prefix(ctx.prefix)
        recorded_shim(ctx, shim.SHIM.read_bytes())
        (ctx.game / builds.EXE).parent.mkdir(parents=True)
        (ctx.game / builds.EXE).write_bytes(b"game")
        (ctx.game / builds.SDL).write_bytes(b"SDL")
        files = builds.GameFiles.inspect(ctx.game)
        before = snapshot(ctx.game)
        gate = WorkshopReadyFix()
        args = [
            "--only",
            gate.id,
            "--game-dir",
            str(ctx.game),
            "--prefix",
            str(ctx.prefix),
            "--state-dir",
            str(ctx.state),
        ]
        with patch.dict(builds.SUPPORTED, {(files.exe, files.sdl): "27064903"}):
            for action, expected in (
                ("status", "stock"),
                ("install", "installed"),
                ("install", "installed"),
                ("status", "installed"),
                ("uninstall", "stock"),
                ("status", "stock"),
            ):
                check(main([action, *args]) == 0, f"CLI failed: {action}")
                check(gate.status(ctx).state == expected, f"Expected {expected} after {action}")
                if expected == "installed":
                    check(
                        hash_file(ctx.prefix / workshop.DLL) == hash_file(workshop.RUNTIME),
                        "Installed DLL differs from build",
                    )
        check(snapshot(ctx.game) == before, "Game files changed")
        check(
            not (ctx.prefix / workshop.ROOT).exists()
            and not (ctx.state / workshop.RECORD).exists(),
            "Leftover workshop files",
        )
        print("PASS workshop-ready CLI lifecycle and built artifacts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "original", nargs="?", type=Path, help="Stock executable or original backup"
    )
    parser.add_argument("--game-dir", type=Path, default=GAME)
    parser.add_argument("--only", choices=("fd-range", "workshop-ready"))
    args = parser.parse_args()
    if args.only != "fd-range":
        run_workshop()
    if args.only != "workshop-ready":
        backup = fix.backup_path(STATE)
        run(
            args.original or (backup if backup.exists() else args.game_dir / fix.NAME),
            args.game_dir,
        )
