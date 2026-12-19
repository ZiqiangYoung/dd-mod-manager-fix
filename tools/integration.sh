#!/usr/bin/env bash
# All writes and Wine sessions run in a disposable prefix.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ${1:-} != --help && ${1:-} != -h ]]; then
    bash tools/build.sh --with-tests
fi
exec python3 -Bu -m tests.integration "$@"
