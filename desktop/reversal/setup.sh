#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
app="$HOME/Library/Application Support/com.sellthenews.desktop"
rv="$app/Reversal/v1"
mkdir -p "$rv"
uv="$PWD/../.tools/uvpkg/bin/uv"
if ! test -x "$uv"; then uv="$PWD/uv"; fi
if ! test -x "$uv"; then
 uv="$rv/uvpkg/bin/uv"
 test -x "$uv" || /usr/bin/python3 -Im pip install --target "$rv/uvpkg" uv==0.14.0
fi
export UV_SYSTEM_CERTS=true
base="$app/Research/cpython/cpython-3.12.16-macos-aarch64-none/bin/python3.12"
if ! test -x "$base"; then
 "$uv" python install --install-dir "$rv/cpython" --no-bin 3.12.16
 base="$rv/cpython/cpython-3.12.16-macos-aarch64-none/bin/python3.12"
fi
test -x "$rv/venv/bin/python" || "$uv" venv "$rv/venv" --python "$base"
"$uv" pip install --python "$rv/venv/bin/python" -r requirements.lock
"$uv" pip check --python "$rv/venv/bin/python"
