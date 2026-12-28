#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
r="${1:-.tools/dev}"
bash scripts/runtime.sh "$r/runtime"
bash scripts/lean.sh "$r"
mkdir -p "$r/lab/templates"
rsync -a --delete --delete-excluded --exclude '__pycache__' --exclude 'engine.py' --exclude 'account.py' lab/ "$r/lab/"
cp public/ResearchLicenses.txt "$r/"
