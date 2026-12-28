#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$HOME/.cargo/bin:$PATH"
export MACOSX_DEPLOYMENT_TARGET=13.0
export DYLD_LIBRARY_PATH="$PWD/node_modules/@duckdb/node-bindings-darwin-arm64"
cd src-tauri
cargo test --release --locked "$@"
