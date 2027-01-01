#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$HOME/.cargo/bin:$PATH"
unset VITE_REVERSAL_PREVIEW
npm run tauri -- build --bundles app
app="src-tauri/target/release/bundle/macos/Sell the News.app"
lib="$app/Contents/Frameworks/libduckdb.dylib"
[[ -x "$app/Contents/MacOS/sell-the-news" ]] || { echo "missing app executable" >&2; exit 1; }
[[ -f "$lib" ]] || { echo "missing libduckdb framework" >&2; exit 1; }
lipo "$lib" -thin arm64 -output "$lib.arm"
mv "$lib.arm" "$lib"
codesign --force --sign - "$lib"
bash scripts/engine.sh "$app/Contents/Resources/Backtest"
bash scripts/webreader.sh "$app/Contents/MacOS/WebReader"
test -s "$app/Contents/Resources/channels/models/weights.json"
test -s "$app/Contents/Resources/channels/index.py"
test -s "$app/Contents/Resources/channels/adjustments.py"
test -s "$app/Contents/Resources/Backtest/lab/channel_archive.py"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
deps="$(otool -L "$app/Contents/MacOS/sell-the-news")"
[[ "$deps" == *"@rpath/libduckdb.dylib"* ]] || {
  echo "sell-the-news is missing the libduckdb runtime dependency" >&2
  exit 1
}
otool -L "$app/Contents/MacOS/sell-the-news"
