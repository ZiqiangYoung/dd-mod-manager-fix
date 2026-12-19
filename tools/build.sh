#!/usr/bin/env bash
# Cross-compile both fixes without touching the Steam installation.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --with-tests ) ]]; then
    echo "Usage: bash tools/build.sh [--with-tests]" >&2
    exit 2
fi

version=$(<tools/.zig-version)
zig=${ZIG:-}
if [[ -z $zig ]]; then
    zig=$(command -v zig || printf '%s\n' "$HOME/.local/bin/zig")
fi
if ! command -v "$zig" >/dev/null || [[ $("$zig" version) != "$version" ]]; then
    echo "Zig $version required. Set ZIG to its executable path." >&2
    exit 1
fi
sha256sum -c third_party/godot/SHA256SUMS

mkdir -p build
export ZIG_GLOBAL_CACHE_DIR="$PWD/build/zig-cache"
export ZIG_LOCAL_CACHE_DIR="$PWD/build/zig-local-cache"
stage=$(mktemp -d build/stage.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
flags=(-target x86_64-windows-gnu -Os -Wall -Wextra -Werror -s)
artifacts=(ddfix_fd_probe.dll powershell.exe)
"$zig" cc "${flags[@]}" -std=c++17 -fno-exceptions -fno-rtti -fno-threadsafe-statics \
    -Ithird_party/godot -shared src/fixes/fd_range/fd_probe.cpp -o "$stage/ddfix_fd_probe.dll" -ladvapi32
"$zig" cc "${flags[@]}" -municode -static src/fixes/powershell_shim/powershell.c \
    -o "$stage/powershell.exe" -ladvapi32

if [[ $# -eq 1 ]]; then
    artifacts+=(TestHolder.exe probe.exe)
    "$zig" cc "${flags[@]}" -static tests/integration/fd_range/test_process.c -o "$stage/TestHolder.exe"
    "$zig" cc "${flags[@]}" -municode -static tests/integration/powershell_shim/probe.c -o "$stage/probe.exe"
fi
for artifact in "${artifacts[@]}"; do
    mv -T "$stage/$artifact" "build/$artifact"
done
sha256sum build/ddfix_fd_probe.dll build/powershell.exe
