#!/usr/bin/env bash
# Pass a standalone SDL2.dll fixture and the Proton 11 installation directory.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "Usage: bash $0 /path/to/isolated/SDL2.dll /path/to/Proton-11" >&2
    exit 2
fi
sdl=$(realpath -e "$1")
proton=$(realpath -e "$2")
grep -F 'proton-11.' "$proton/version"
cd "$(dirname "$0")/../../.."
work=$(mktemp -d /tmp/ddfix-sdl.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/home"
cp "$sdl" "$work/SDL2.dll"
cp build/TestGame.exe build/TestAdapter.exe "$work/"
sha256sum "$work/SDL2.dll"
root=$PWD
cd "$work"
isolated=(env -i "HOME=$work/home" "WINEPREFIX=$work/pfx" "PATH=$PATH" "TMPDIR=$work"
          LC_ALL=C.UTF-8 WINEDEBUG=-all)
wine="$proton/files/bin/wine"
timeout 60 "${isolated[@]}" "$wine" wineboot -i
dir=pfx/drive_c/DDModManagerFix/workshop-ready/v1
mkdir -p "$dir"
cp "$root/build/ddfix_workshop_ready.dll" "$dir/"
timeout 30 "${isolated[@]}" "$wine" TestGame.exe
printf '%s\n' '{"version":1,"mods":[{"source":"Steam","name":"123"}]}' > "pfx/drive_c/test profile.json"
timeout 30 "${isolated[@]}" "$wine" TestAdapter.exe -profile test -mod_profile 'C:/test profile.json'
timeout 30 "${isolated[@]}" "$proton/files/bin/wineserver" -w
logs=(pfx/drive_c/users/*/AppData/Local/dd-mod-manager-fix/workshop-ready.log)
cat "${logs[@]}"
[[ $(grep -hcF 'TestGame SDL_DYNAPI_entry v1 0x1a60 OK' "${logs[@]}") == 1 ]]
