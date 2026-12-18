#!/usr/bin/env bash
# Ship only the local installer, its resources and a freshly checked probe.
set -euo pipefail
cd "$(dirname "$0")/.."
bash check.sh

mkdir -p dist
archive=dd1-status-fix-mm-0.9.22.tar.gz
stage=$(mktemp -d dist/stage.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
tar --format=gnu --owner=0 --group=0 --mtime=@0 --mode='u+rwX,go+rX,go-w' \
    --transform='s,^,dd1-status-fix/,' -cf - \
    README.md docs/development.md docs/verification.txt install.py test_install.py \
    dd1_status_fix/{__init__,config,files,installer,pack}.py \
    godot/{SessionGate.gd,status.gdextension} .build/dd1_status_probe.dll \
    third_party/godot/gdextension_interface.h | gzip -n > "$stage/$archive"
mv "$stage/$archive" dist/
(cd dist && sha256sum "$archive" | tee "$archive.sha256")
