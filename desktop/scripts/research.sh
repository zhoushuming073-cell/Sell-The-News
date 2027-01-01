#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
umask 077
rt="$HOME/Library/Application Support/com.sellthenews.desktop/Research"
mkdir -p "$rt"
uv=.tools/uvpkg/bin/uv
if ! test -x "$uv"; then python3 -Im pip install --target .tools/uvpkg uv==0.14.0; fi
base="$rt/cpython/cpython-3.12.16-macos-aarch64-none"
test -x "$base/bin/python3.12" || "$uv" python install --install-dir "$rt/cpython" --no-bin 3.12.16
test -x "$rt/venv/bin/python" || "$uv" venv "$rt/venv" --python "$base/bin/python3.12"
"$uv" pip install --python "$rt/venv/bin/python" -r research/requirements.lock
"$uv" pip check --python "$rt/venv/bin/python"
