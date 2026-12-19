#!/usr/bin/env python3
"""Exercise the real manager and probe in a temporary copy, never in the game."""

import argparse
import shutil
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.cli import manage
from src.core import GAME, STATE, Context, check, hash_file
from src.fixes.fd_range import FdRangeFix, fix, pck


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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "original", nargs="?", type=Path, help="Stock executable or original backup"
    )
    parser.add_argument("--game-dir", type=Path, default=GAME)
    args = parser.parse_args()
    backup = fix.backup_path(STATE)
    run(args.original or (backup if backup.exists() else args.game_dir / fix.NAME), args.game_dir)
