"""Paths and compatible stock binaries for DD1 Mod Manager 0.9.22."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GODOT = ROOT / "godot"
STEAM = Path.home() / ".local/share/Steam"
GAME = STEAM / "steamapps/common/DarkestDungeon"
STATE = Path.home() / ".local/share/dd1-status-fix"

NAME = "DD1 Mod Manager Desktop.exe"
DLL = "dd1_status_probe.dll"
PROBE = ROOT / ".build" / DLL
HELPER = Path("tools/mod_manager/addons/steam_workshop/bin/steam_workshop_helper.exe")
API = HELPER.with_name("steam_api64.dll")

ORIGINAL = "bbf2963a5b9ef1458e4c9dba5d7e3da1d4a743decbc2d0188c0e4d55276e1c69"
HELPER_HASH = "ecfcda6a2b196fcbdc9200196f95f95bf9068da638aa0829fb42c8abc65ac311"
API_HASH = "46688ecd8849a86bf8b807c5de1adbb8b8dddaa48583d68b3518b72c77c15bd0"


def backup_path(state: Path) -> Path:
    return state / f"original-{ORIGINAL}.exe"
