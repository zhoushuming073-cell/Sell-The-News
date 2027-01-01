#!/bin/bash
# Run the local model and packaged LEAN against a throwaway Lab database.
set -euo pipefail
cd "$(dirname "$0")/.."
rt="$HOME/Library/Application Support/com.sellthenews.desktop/Research"
py="$rt/venv/bin/python"
export LAB_RUNTIME="${LAB_RUNTIME:-$PWD/src-tauri/target/release/bundle/macos/Sell the News.app/Contents/Resources/Backtest}"
export LAB_SOURCE="$(cat "$rt/../source")"
export LAB_SIGNALS="$(mktemp "$PWD/.tools/model-XXXXXXXX")"
trap 'rm -f "$LAB_SIGNALS"' EXIT
"$py" -IB -m unittest discover -s tests/research
"$py" -IB - <<'PY' | DYLD_LIBRARY_PATH="$rt/venv/lib/python3.12/site-packages/sklearn/.dylibs" "$py" -IBu "$LAB_RUNTIME/../Research/engine.py" rank >"$LAB_SIGNALS"
from pathlib import Path
import os, json
root=Path(os.environ["LAB_SOURCE"])
files=next(parts for p in [root/"US_Equities/parquet",root/"parquet",root]
           if (parts:=sorted(str(f) for f in p.glob("daily_bars_split/year=*/data_*.parquet"))))
print(json.dumps(dict(pool="AAPL MSFT META AMD NVDA AMZN GOOGL TSLA JPM XOM",horizon=5,files=files)))
PY
bash scripts/test.sh packaged_model -- --ignored --nocapture
