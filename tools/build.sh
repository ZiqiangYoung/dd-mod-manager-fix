#!/usr/bin/env bash
# Cross-compile the Windows extension without touching the Steam installation.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --with-tests ) ]]; then
    echo "Usage: bash tools/build.sh [--with-tests]" >&2
    exit 2
fi

version=$(<tools/.zig-version)
zig=${ZIG:-zig}
if ! command -v "$zig" >/dev/null || [[ $("$zig" version) != "$version" ]]; then
    echo "Zig $version required. Set ZIG to its executable path." >&2
    exit 1
fi
sha256sum -c src/third_party/godot/SHA256SUMS

mkdir -p build
export ZIG_GLOBAL_CACHE_DIR="${ZIG_GLOBAL_CACHE_DIR:-$PWD/build/zig-cache}"
stage=$(mktemp -d build/stage.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
flags=(-target x86_64-windows-gnu -Os -Wall -Wextra -Werror -s)
"$zig" cc "${flags[@]}" -std=c++17 -fno-exceptions -fno-rtti -fno-threadsafe-statics \
    -Isrc/third_party/godot -shared src/fd_probe.cpp -o "$stage/fix_proton_fd_range_overflow.dll" -ladvapi32

if [[ $# -eq 1 ]]; then
    "$zig" cc "${flags[@]}" -static tests/integration/test_process.c -o "$stage/TestHolder.exe"
    mv "$stage/TestHolder.exe" build/
fi
mv "$stage/fix_proton_fd_range_overflow.dll" build/
sha256sum build/fix_proton_fd_range_overflow.dll
