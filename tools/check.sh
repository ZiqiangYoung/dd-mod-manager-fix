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
if [[ $# -eq 1 ]]; then
    export PATH="$PWD/build/tools/bin:$PATH"
    ruff check --config tools/ruff.toml src tests
    ruff format --check --config tools/ruff.toml src tests
    clang-format --style=file:tools/.clang-format --dry-run --Werror src/fd_probe.cpp tests/integration/test_process.c
fi
python3 -B -m unittest discover -s tests -t . -v
bash tools/build.sh --with-tests
exports=$(LC_ALL=C objdump -p build/fix_proton_fd_range_overflow.dll)
grep -F 'file format pei-x86-64' <<< "$exports"
grep -E '[[:space:]]fix_proton_fd_range_overflow_init$' <<< "$exports"
