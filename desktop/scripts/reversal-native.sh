#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
identifier=com.sellthenews.channels.reversalpreview
bundle="$PWD/src-tauri/target/release/bundle/macos/Sell the News Channels QA.app"
preview="$HOME/Library/Application Support/$identifier"
test "$(plutil -extract CFBundleIdentifier raw "$bundle/Contents/Info.plist")" = "$identifier"
codesign --verify --deep --strict "$bundle"
store="$preview/Reversal/v7"
if [[ -e "$store" ]]; then
  mv "$store" "$preview/Reversal/earlier-$(date +%s)-$$"
fi
mkdir -p "$store"
# Only read a disposable private copy. Native tests deliberately change labels and undo them.
cp -c "${V7_QA_FIXED:-.tools/channels7/asof/active/signals.sqlite}" "$store/signals.sqlite"
cp -c "${V7_QA_MARKET:-.tools/channels7/pilot/market.sqlite}" "$store/market.sqlite"
env -i HOME="$HOME" USER="$USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin TMPDIR="$TMPDIR" STN_REVERSAL_CHECK=1 "$bundle/Contents/MacOS/sell-the-news"
