#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PWD/.tools/bin:$HOME/.cargo/bin:$PATH"
npm ci --no-audit --no-fund
npm test
bash scripts/engine.sh
.tools/dev/runtime/bin/python3.13 -IB -m unittest discover -s tests/lab
bash scripts/test.sh
npm run package
