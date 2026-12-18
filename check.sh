#!/usr/bin/env bash
# Checks shared by local development and CI. No Steam files or Wine required.
set -euo pipefail
cd "$(dirname "$0")"
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --lint ) ]]; then
    echo "Usage: bash check.sh [--lint]" >&2
    exit 2
fi
for script in build.sh check.sh integration.sh scripts/package.sh; do
    bash -n "$script"
done
if [[ $# -eq 1 ]]; then
    export PATH="$PWD/.build/tools/bin:$PATH"
    ruff check .
    ruff format --check .
    clang-format --dry-run --Werror native/status.cpp tests/integration/test_process.c
fi
python3 -B -m unittest discover -s tests -t . -v
bash build.sh --with-tests
exports=$(LC_ALL=C objdump -p .build/dd1_status_probe.dll)
grep -F 'file format pei-x86-64' <<< "$exports"
grep -E '[[:space:]]dd1_status_init$' <<< "$exports"
