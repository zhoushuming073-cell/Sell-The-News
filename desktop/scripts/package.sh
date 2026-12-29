#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$HOME/.cargo/bin:$PATH"
npm run tauri -- build --bundles app
app="src-tauri/target/release/bundle/macos/Sell the News.app"
lib="$app/Contents/Frameworks/libduckdb.dylib"
lipo "$lib" -thin arm64 -output "$lib.arm"
mv "$lib.arm" "$lib"
codesign --force --sign - "$lib"
bash scripts/engine.sh "$app/Contents/Resources/Backtest"
mkdir -p "$app/Contents/Resources/Research"
cp research/*.py research/signal.txt research/requirements.txt research/macos.lock "$app/Contents/Resources/Research/"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
otool -L "$app/Contents/MacOS/sell-the-news"
