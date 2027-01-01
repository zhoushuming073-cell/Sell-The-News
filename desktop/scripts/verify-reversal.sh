#!/bin/bash
# Offline release gates. Supply a standalone sqlite3_backup of a quiescent Lab.
# No commands write to the installed app, active Lab, reviews or source market data.
set -euo pipefail
cd "$(dirname "$0")/.."
data="$HOME/Library/Application Support/com.sellthenews.desktop"
app="src-tauri/target/release/bundle/macos/Sell the News.app"
pair="${1:?a completed directory containing market.sqlite and signals.sqlite}"
old="${2:?standalone Lab backup}"
research="${3:-}"
export PATH="$PWD/.tools/bin:$HOME/.cargo/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export LAB_RUNTIME="$PWD/$app/Contents/Resources/Backtest"
export LAB_CHANNEL_WATCH="$(cd "$pair" && pwd)/signals.sqlite"
export LAB_SOURCE="$(cat "$data/source")"
py="$data/Research/venv/bin/python"
embedded="$LAB_RUNTIME/runtime/bin/python3.13"
"$py" -B tests/channels/package_check.py "$app" "$data" "$pair" "$old"
"$py" -B -m unittest discover -s tests/channels
PYTHONPATH=lab "$embedded" -B -m unittest discover -s tests/lab
"$py" -B tests/channels/acceptance.py "$LAB_CHANNEL_WATCH"
"$embedded" -IB tests/channels/feedback_probe.py "$app/Contents/Resources/channels/worker.py" "$LAB_CHANNEL_WATCH"
if [[ -n "$research" ]]; then
  "$py" -B tests/channels/parity.py "$research" "$LAB_CHANNEL_WATCH"
fi
npm test
node tests/channels/chart.mjs
V7_INPUT="$pair" PY="$embedded" node tests/channels/studio.mjs
UI_PRODUCTION=1 npm run test:progressive
UI_PRODUCTION=1 node tests/ui/desktop.mjs
bash scripts/test.sh
bash scripts/test.sh packaged_channels -- --ignored --nocapture
bash scripts/verify.sh
