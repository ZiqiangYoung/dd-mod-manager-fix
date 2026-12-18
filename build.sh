#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p .build
printf '%s  %s\n' 355ff4c6254fdd434ea16d9a8ef0f18e3f95aeb3e3f00d98db10769ece3c7fe5 gdextension_interface.h | sha256sum -c -
zig cc -target x86_64-windows-gnu -Os -Wall -Wextra -Werror -std=c++17 \
    -fno-exceptions -fno-rtti -fno-threadsafe-statics -shared -s status.cpp \
    -o .build/dd1_status_probe.dll -ladvapi32
