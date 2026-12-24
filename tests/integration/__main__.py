"""Exercise the selected fixes in a disposable Proton prefix."""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from src.core import GAME, STATE, STEAM, Context, check
from src.fixes.fd_range import fix
from src.fixes.powershell_shim.wine import flush_wineserver, wine_context
from src.fixes.workshop_ready import builds

from .fd_range import check as fd_range
from .powershell_shim import check as powershell_shim
from .workshop_ready import check as workshop_ready


def prepare_prefix(work: Path, source: Path) -> Path:
    prefix = work / "prefix"
    drive = prefix / "drive_c"
    appdata = drive / "users/steamuser/AppData"
    (appdata / "Local/Temp").mkdir(parents=True)
    (appdata / "Roaming").mkdir()
    for name in ("system.reg", "user.reg", "userdef.reg", ".update-timestamp"):
        shutil.copy2(source / name, prefix / name)
    for name in ("windows", "ProgramData", "Program Files (x86)", "Program Files"):
        # Keep Proton's DLL links. Do not copy the user's profile or saves.
        shutil.copytree(source / "drive_c" / name, drive / name, symlinks=True)
    system32 = drive / "windows/system32"
    check(system32.resolve() == system32, "Expected a private system32 directory")

    devices = prefix / "dosdevices"
    devices.mkdir()
    (devices / "c:").symlink_to("../drive_c")
    (devices / "z:").symlink_to("/")
    (devices / "s:").symlink_to(work / "steam")
    return prefix


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite", choices=("all", "fd-range", "powershell-shim", "workshop-ready"), default="all"
    )
    parser.add_argument(
        "--cases",
        nargs="+",
        choices=fd_range.FRAMES,
        default=list(fd_range.FRAMES),
        help="fd-range cases to run (default: all)",
    )
    parser.add_argument(
        "--game-dir",
        type=Path,
        help="Read fd-range tools and SDL2.dll from this directory (default: offline manager fixtures and Steam SDL2.dll)",
    )
    parser.add_argument("--original", type=Path, help="Stock executable or backup for fd-range")
    parser.add_argument(
        "--prefix", type=Path, help="Proton prefix to copy (defaults to a fresh prefix)"
    )
    parser.add_argument(
        "--wine", type=Path, help="Override the Wine executable detected from the prefix"
    )
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ddfix.") as tmp:
        work = Path(tmp)
        fresh = args.prefix is None
        if fresh:
            prefix = work / "prefix"
            loader = args.wine or STEAM / "steamapps/common/Proton 11.0/files/bin/wine"
            wine, _ = wine_context(prefix, loader)
        else:
            source = args.prefix
            wine, _ = wine_context(source, args.wine)
            prefix = prepare_prefix(work, source)
        ctx = Context(work / "test", prefix, work / "state", wine)
        home = work / "home"
        home.mkdir()
        # The installer's own Wine calls must also inherit the scratch home.
        for key in (
            "DISPLAY",
            "WAYLAND_DISPLAY",
            "DDFIX_TRACE",
            "SDL_DYNAMIC_API",
            "DDFIX_WORKSHOP_READY_VERSION",
            "DDFIX_WORKSHOP_READY_INTENT",
            "DDFIX_WORKSHOP_READY_MOD_PROFILE",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
        ):
            os.environ.pop(key, None)
        os.environ.update(
            HOME=str(home),
            WINEPREFIX=str(prefix),
            WINEDLLOVERRIDES="winemenubuilder.exe=d;mscoree,mshtml=d",
        )
        _, env = wine_context(prefix, wine)
        try:
            if fresh:
                subprocess.run([wine, "wineboot", "-i"], cwd=work, env=env, timeout=60, check=True)
                flush_wineserver(wine, env)
                (prefix / "dosdevices/s:").symlink_to(work / "steam")
            # Finish prefix changes before starting the manager. Its Wine
            # processes may outlive the headless runner and trip require_idle.
            if args.suite in ("all", "powershell-shim"):
                powershell_shim.run(work, ctx)
            if args.suite in ("all", "workshop-ready"):
                workshop_ready.run(work, ctx, (args.game_dir or GAME) / builds.SDL)
            if args.suite in ("all", "fd-range"):
                backup = fix.backup_path(STATE)
                if args.game_dir is None:
                    fd_range.prepare_offline(work, ctx, args.original or backup)
                else:
                    original = args.original or (
                        backup if backup.exists() else args.game_dir / fix.NAME
                    )
                    fd_range.prepare(work, ctx, args.game_dir, original)
                for label in args.cases:
                    fd_range.probe(work, wine, label)
        finally:
            flush_wineserver(wine, env)


if __name__ == "__main__":
    main()
