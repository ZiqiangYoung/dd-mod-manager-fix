"""Run the stock and patched manager in a disposable Wine prefix."""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from dd1_status_fix import config
from dd1_status_fix.files import check, hash_file
from dd1_status_fix.installer import manage, verify_dependencies

from .check import FRAMES, probe


def prepare(work: Path, prefix: Path, game: Path, original: Path) -> None:
    check(hash_file(original) == config.ORIGINAL, f"Expected stock DD1 MM 0.9.22: {original}")
    verify_dependencies(game)
    home = work / "home"
    home.mkdir()
    target = work / "prefix"
    drive = target / "drive_c"
    appdata = drive / "users/steamuser/AppData"
    (appdata / "Local/Temp").mkdir(parents=True)
    (appdata / "Roaming").mkdir()
    for name in ("system.reg", "user.reg", "userdef.reg", ".update-timestamp"):
        shutil.copy2(prefix / name, target / name)
    for name in ("windows", "ProgramData", "Program Files (x86)", "Program Files"):
        # Keep Proton's DLL links. Do not copy the user's profile or saves.
        subprocess.run(["cp", "-a", prefix / "drive_c" / name, drive], check=True)

    devices = target / "dosdevices"
    devices.mkdir()
    (devices / "c:").symlink_to("../drive_c")
    (devices / "z:").symlink_to("/")
    (devices / "s:").symlink_to(work / "steam")
    common = work / "steam/steamapps/common"
    common.mkdir(parents=True)
    patched = work / "test"
    (common / "DarkestDungeon").symlink_to(patched)
    for folder in (work / "baseline", patched):
        folder.mkdir()
        for name in ("tools", "addons"):
            shutil.copytree(game / name, folder / name)
        for name in ("steam_appid.txt", "pin", "manifest.json"):
            shutil.copy2(game / name, folder / name)
        shutil.copy2(original, folder / config.NAME)

    manage("install", patched, work / "backup")
    holder = config.ROOT / ".build/TestHolder.exe"
    check(holder.stat().st_size < 50_000, "Unexpected test process size")
    for name in ("TestHolder.exe", "Darkest.exe"):
        shutil.copyfile(holder, patched / name)
    shutil.copyfile(Path(__file__).with_name("stress.gd"), work / "stress.gd")


def main() -> None:
    apps = config.STEAM / "steamapps"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-dir", type=Path, default=config.GAME)
    parser.add_argument("--original", type=Path, help="Stock executable or original backup")
    parser.add_argument("--prefix", type=Path, default=apps / "compatdata/262060/pfx")
    parser.add_argument("--wine", type=Path, default=apps / "common/Proton 11.0/files/bin/wine")
    parser.add_argument("--cases", nargs="+", choices=FRAMES, default=list(FRAMES))
    args = parser.parse_args()
    wine = args.wine.absolute()
    check(os.access(wine, os.X_OK), f"Wine executable unavailable: {wine}")
    backup = config.backup_path(config.STATE)
    original = args.original or (backup if backup.exists() else args.game_dir / config.NAME)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ddfix.") as tmp:
        work = Path(tmp)
        prepare(work, args.prefix, args.game_dir, original)
        for label in args.cases:
            probe(work, wine, label)


if __name__ == "__main__":
    main()
