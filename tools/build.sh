#!/usr/bin/env bash
# Cross-compile the fixes without touching the Steam installation.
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
artifacts=(ddfix_fd_probe.dll powershell.exe ddfix_workshop_ready.dll)
ps=src/fixes/powershell_shim
wr=src/fixes/workshop_ready
tests=tests/integration/workshop_ready
"$zig" cc "${flags[@]}" -std=c11 -shared "$wr"/{bootstrap,game,profile,runtime}.c \
    -o "$stage/ddfix_workshop_ready.dll" -lbcrypt -lshell32
"$zig" cc "${flags[@]}" -std=c++17 -fno-exceptions -fno-rtti -fno-threadsafe-statics \
    -Ithird_party/godot -shared src/fixes/fd_range/fd_probe.cpp -o "$stage/ddfix_fd_probe.dll" -ladvapi32
"$zig" cc "${flags[@]}" -municode -static "$ps"/{powershell,launch_policy}.c "$wr/profile.c" \
    -o "$stage/powershell.exe" -ladvapi32 -lshell32

if [[ $# -eq 1 ]]; then
    artifacts+=(TestExtension.dll TestHolder.exe probe.exe TestGame.exe TestAdapter.exe workshop-core launch-policy)
    "$zig" cc "${flags[@]}" -static -I"$wr" "$tests/test_game.c" -o "$stage/TestGame.exe"
    "$zig" cc "${flags[@]}" -UNDEBUG -static -I"$wr" "$tests/adapter.c" \
        "$wr"/{profile,runtime}.c -o "$stage/TestAdapter.exe" -lbcrypt -lshell32
    "$zig" cc -std=c11 -O1 -UNDEBUG -Wall -Wextra -Werror -I"$wr" "$tests/core.c" \
        "$wr"/{profile,runtime}.c -o "$stage/workshop-core"
    "$zig" cc -O1 -UNDEBUG -Wall -Wextra -Werror -I"$ps" tests/integration/powershell_shim/policy.c \
        "$wr/profile.c" -o "$stage/launch-policy"
    "$zig" cc "${flags[@]}" -std=c++17 -fno-exceptions -fno-rtti -shared -Ithird_party/godot \
        tests/integration/fd_range/fixture.cpp -o "$stage/TestExtension.dll"
    "$zig" cc "${flags[@]}" -static tests/integration/fd_range/test_process.c -o "$stage/TestHolder.exe"
    "$zig" cc "${flags[@]}" -municode -static tests/integration/powershell_shim/probe.c -o "$stage/probe.exe"
fi
for artifact in "${artifacts[@]}"; do
    mv -T "$stage/$artifact" "build/$artifact"
done
sha256sum build/ddfix_fd_probe.dll build/powershell.exe build/ddfix_workshop_ready.dll
