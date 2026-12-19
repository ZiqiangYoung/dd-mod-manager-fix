#!/usr/bin/env python3
"""Exercise the real manager and probe in a temporary copy, never in the game."""

import argparse
import shutil
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import fix_proton_fd_range_overflow as fix


def run(original: Path, game: Path = fix.GAME) -> None:
    fix.check(fix.hash_file(original) == fix.ORIGINAL, f"Expected stock DD1 MM 0.9.22: {original}")
    with tempfile.TemporaryDirectory(prefix="ddfix-smoke.") as tmp:
        folder = Path(tmp) / "game"
        state = Path(tmp) / "backup"
        (folder / fix.HELPER).parent.mkdir(parents=True)
        for name in (fix.HELPER, fix.API):
            shutil.copyfile(game / name, folder / name)
        exe = folder / fix.NAME
        shutil.copy2(original, exe)
        before = stat.S_IMODE(exe.stat().st_mode)

        fix.check(fix.manage("status", folder, state) == "stock", "Expected stock manager")
        fix.manage("install", folder, state)
        first = fix.hash_file(exe)
        fix.check(fix.hash_file(fix.backup_path(state)) == fix.ORIGINAL, "Incorrect backup")
        fix.manage("install", folder, state)
        fix.check(first == fix.hash_file(exe), "Repeated install changed the manager")
        fix.check(fix.manage("status", folder, state) == "installed", "Expected installed status")
        fix.manage("uninstall", folder, state)
        fix.check(fix.hash_file(exe) == fix.ORIGINAL, "Original manager was not restored")
        fix.check(not (folder / fix.DLL).exists(), "DLL left behind")
        fix.check(stat.S_IMODE(exe.stat().st_mode) == before, "Original file mode was not restored")
        fix.manage("install", folder, state)
        fix.check(fix.hash_file(exe) == first, "Reinstall generated different manager bytes")

        exe.write_bytes(b"new build")
        for action in ("install", "uninstall"):
            try:
                fix.manage(action, folder, state)
            except RuntimeError as exc:
                fix.check("Unknown manager version" in str(exc), f"Unexpected failure: {exc}")
            else:
                raise AssertionError("Accepted an unknown version")
            fix.check(exe.read_bytes() == b"new build", "Overwrote an unknown version")
        print("PASS install, idempotence, restore, reinstall and foreign build checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "original", nargs="?", type=Path, help="Stock executable or original backup"
    )
    parser.add_argument("--game-dir", type=Path, default=fix.GAME)
    args = parser.parse_args()
    backup = fix.backup_path(fix.STATE)
    run(args.original or (backup if backup.exists() else args.game_dir / fix.NAME), args.game_dir)
