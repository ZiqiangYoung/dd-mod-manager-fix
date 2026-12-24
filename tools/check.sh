#!/usr/bin/env bash
# Checks shared by local development and CI. No Steam files or Wine required.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --lint ) ]]; then
    echo "Usage: bash tools/check.sh [--lint]" >&2
    exit 2
fi
for script in tools/*.sh; do
    bash -n "$script"
done
bash -n tests/integration/workshop_ready/run.sh
if [[ $# -eq 1 ]]; then
    export PATH="$PWD/build/tools/bin:$PATH"
    ruff check --config tools/ruff.toml dd-mod-manager-fix src tests
    ruff format --check --config tools/ruff.toml dd-mod-manager-fix src tests
    clang-format --style=file:tools/.clang-format --dry-run --Werror \
        src/fixes/fd_range/fd_probe.cpp src/fixes/powershell_shim/*.[ch] \
        src/fixes/workshop_ready/*.[ch] tests/integration/workshop_ready/*.c \
        tests/integration/fd_range/test_process.c tests/integration/powershell_shim/*.c
fi
python3 -B -m unittest discover -s tests -t . -v
bash tools/build.sh --with-tests
build/workshop-core
build/launch-policy
workshop=$(LC_ALL=C objdump -p build/ddfix_workshop_ready.dll)
grep -F 'file format pei-x86-64' <<< "$workshop"
grep -E '[[:space:]]SDL_DYNAPI_entry$' <<< "$workshop"
exports=$(LC_ALL=C objdump -p build/ddfix_fd_probe.dll)
grep -F 'file format pei-x86-64' <<< "$exports"
grep -E '[[:space:]]ddfix_fd_probe_init$' <<< "$exports"
shim=$(LC_ALL=C objdump -p build/powershell.exe)
grep -F 'file format pei-x86-64' <<< "$shim"
