#!/usr/bin/env python3
"""Exercise the real manager and probe in a temporary copy, never in the game."""

import argparse
import shutil
import stat
import tempfile
from pathlib import Path

from dd1_status_fix import config
from dd1_status_fix.files import check, hash_file
from dd1_status_fix.installer import manage


def run(original: Path, game: Path = config.GAME) -> None:
    check(hash_file(original) == config.ORIGINAL, f"Expected stock DD1 MM 0.9.22: {original}")
    with tempfile.TemporaryDirectory(prefix="dd1-smoke.") as tmp:
        folder = Path(tmp) / "game"
        state = Path(tmp) / "backup"
        (folder / config.HELPER).parent.mkdir(parents=True)
        for name in (config.HELPER, config.API):
            shutil.copyfile(game / name, folder / name)
        exe = folder / config.NAME
        shutil.copy2(original, exe)
        before = stat.S_IMODE(exe.stat().st_mode)

        check(manage("status", folder, state) == "stock", "Expected stock manager")
        manage("install", folder, state)
        first = hash_file(exe)
        check(hash_file(config.backup_path(state)) == config.ORIGINAL, "Incorrect backup")
        manage("install", folder, state)
        check(first == hash_file(exe), "Repeated install changed the manager")
        check(manage("status", folder, state) == "installed", "Expected installed status")
        manage("uninstall", folder, state)
        check(hash_file(exe) == config.ORIGINAL, "Original manager was not restored")
        check(not (folder / config.DLL).exists(), "DLL left behind")
        check(stat.S_IMODE(exe.stat().st_mode) == before, "Original file mode was not restored")
        manage("install", folder, state)
        check(hash_file(exe) == first, "Reinstall generated different manager bytes")

        exe.write_bytes(b"new build")
        for action in ("install", "uninstall"):
            try:
                manage(action, folder, state)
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
    parser.add_argument("--game-dir", type=Path, default=config.GAME)
    args = parser.parse_args()
    backup = config.backup_path(config.STATE)
    run(
        args.original or (backup if backup.exists() else args.game_dir / config.NAME), args.game_dir
    )
