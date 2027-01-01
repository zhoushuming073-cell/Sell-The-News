#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
target="${1:-.tools/WebReader}"
xcrun swiftc -O -target arm64-apple-macos13.0 native/WebReader.swift -o "$target"
codesign --force --sign - "$target"
