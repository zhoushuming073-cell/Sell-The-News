#!/bin/bash
set -eu
umask 077
cd "$(dirname "$0")/.."
rv="$HOME/Library/Application Support/com.sellthenews.desktop/Reversal/v1"
py="$rv/venv/bin/python"
export DYLD_LIBRARY_PATH="$rv/venv/lib/python3.12/site-packages/sklearn/.dylibs"
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
case "${1:-doctor}" in
 setup) bash reversal/setup.sh; exec "$py" -IB reversal/worker.py doctor;;
 day_view|day_status|day_train|day_tick) exec "$py" -IBu reversal/daily/run.py "$@";;
 test|smoke) exec "$py" -IB -m unittest discover -s tests/reversal;;
 verify)
   bash "$0" setup
   bash "$0" test
   bash "$0" audit
   # Bind evaluation to this run without replacing the user's active model.
   run=$("$py" -IB - <<'PYTHON'
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path("reversal").resolve()))
from worker import api, jobfile, read
key = api({"op": "train", "queue": True})["key"]
print("快速验证", key, file=sys.stderr)
while True:
    job = read(jobfile(key))
    if job["state"] == "done":
        print(json.dumps({"run": key}))
        break
    if job["state"] not in ("running", "queued"):
        sys.exit(job["message"])
    time.sleep(1)
PYTHON
)
   bash "$0" evaluate "$run"
   bash "$0" backtest "$run"
   bash "$0" cases
   bash "$0" scan
   ;;
 *) exec "$py" -IBu reversal/worker.py "$@";;
esac
