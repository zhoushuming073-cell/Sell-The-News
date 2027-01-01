#!/bin/bash
# Build a separately identified test client without news, Agent or sync autostart.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$HOME/.cargo/bin:$PATH" VITE_REVERSAL_PREVIEW=1
base="$HOME/Library/Application Support/com.sellthenews.desktop"
identifier=com.sellthenews.channels.reversalpreview
product="Sell the News Channels QA"
preview="$HOME/Library/Application Support/$identifier"
mkdir -p "$preview" .tools
if [[ -f "$base/source" ]]; then cp "$base/source" "$preview/source"; fi
npm run tauri -- build --bundles app --config "$(printf '{"identifier":"%s","productName":"%s"}' "$identifier" "$product")"
app="src-tauri/target/release/bundle/macos/$product.app"
lib="$app/Contents/Frameworks/libduckdb.dylib"
lipo "$lib" -thin arm64 -output "$lib.arm"
mv "$lib.arm" "$lib"
codesign --force --sign - "$lib"
bash scripts/engine.sh "$app/Contents/Resources/Backtest"
bash scripts/webreader.sh "$app/Contents/MacOS/WebReader"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
echo "$PWD/$app"
