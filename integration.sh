#!/usr/bin/env bash
# Test locally in a private Wine prefix. Never open a real game, save or profile.
set -euo pipefail
cd "$(dirname "$0")"
steam="$HOME/.local/share/Steam"
game="$steam/steamapps/common/DarkestDungeon"
prefix="$steam/steamapps/compatdata/262060/pfx"
wine="$steam/steamapps/common/Proton 11.0/files/bin/wine"
exe='DD1 Mod Manager Desktop.exe'
source_exe="$game/$exe"
expected=$(python3 -B -c 'import pack; print(pack.ORIGINAL)')
backup="$HOME/.local/share/dd1-status-fix/original-$expected.exe"
if [[ -f "$backup" ]]; then source_exe="$backup"; fi
[[ "$(sha256sum "$source_exe" | cut -d' ' -f1)" == "$expected" ]]
work=$(mktemp -d /tmp/ddfix.XXXXXXXX)
trap '[[ -n "$work" && "$work" == /tmp/ddfix.* ]] && rm -rf -- "$work"' EXIT
mkdir -p "$work"/{src,home,baseline,test,steam/steamapps/common,prefix/drive_c/users/steamuser/AppData/{Local/Temp,Roaming}}
cp check.py pack.py stress.gd "$work/src/"
cp -a "$prefix"/{dosdevices,system.reg,user.reg,userdef.reg,.update-timestamp} "$work/prefix/"
cp -a "$prefix/drive_c/"{windows,ProgramData,'Program Files (x86)','Program Files'} "$work/prefix/drive_c/"
ln -sfn "$work/steam" "$work/prefix/dosdevices/s:"
ln -s "$work/test" "$work/steam/steamapps/common/DarkestDungeon"
for folder in baseline test; do
  cp -a "$game"/{tools,addons,steam_appid.txt,pin,manifest.json} "$work/$folder/"
done
cp "$source_exe" "$work/baseline/$exe"
cp .build/dd1_status_probe.dll "$work/test/"
python3 -B - "$source_exe" "$work/test/$exe" <<'PY'
from pathlib import Path
import sys,pack
Path(sys.argv[2]).write_bytes(pack.build(Path(sys.argv[1]).read_bytes()))
PY
zig cc -target x86_64-windows-gnu -Os -static -s test_process.c -o "$work/test/TestHolder.exe"
cp "$work/test/TestHolder.exe" "$work/test/Darkest.exe"
unset DISPLAY WAYLAND_DISPLAY
export HOME="$work/home" WINEPREFIX="$work/prefix" WINEDEBUG=-all WINEFSYNC=1
export WINEDLLOVERRIDES='winemenubuilder.exe=d;mscoree,mshtml=d'
python3 -Bu "$work/src/check.py" "$wine" baseline scenario stress idle
