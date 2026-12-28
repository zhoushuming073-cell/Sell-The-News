#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export LAB_SOURCE="$(cat "$HOME/Library/Application Support/com.sellthenews.desktop/source")"
export LAB_RUNTIME="${LAB_RUNTIME:-$PWD/src-tauri/target/release/bundle/macos/Sell the News.app/Contents/Resources/Backtest}"
export LAB_VERIFY="$(mktemp -d "$PWD/.tools/verify-XXXXXXXX")"
echo "$LAB_VERIFY"
bash scripts/test.sh packaged_spy -- --ignored --nocapture
"$LAB_RUNTIME/runtime/bin/python3.13" -IB scripts/audit_lab.py "$LAB_VERIFY/lab.sqlite"
