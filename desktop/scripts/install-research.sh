#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
test "$(uname -sm)" = 'Darwin arm64' || { echo "需要 Apple Silicon Mac"; exit 1; }
dest="$HOME/Library/Application Support/com.sellthenews.desktop/Research"
umask 077
mkdir -p "$dest"
uv=.tools/uvpkg/bin/uv
if ! test -x "$uv"; then
  python3 -Im pip install --target .tools/uvpkg uv==0.14.0
fi
"$uv" python install 3.12 --no-bin
"$uv" venv --allow-existing --python 3.12 "$dest/venv"
py="$dest/venv/bin/python"
"$uv" pip install --python "$py" -r research/macos.lock
"$uv" pip check --python "$py"
"$py" -IB -c 'from edgar import Company;from fredapi import Fred;import networkx,duckdb,lightgbm;from qlib.data.dataset import DatasetH;from keyring.backends.macOS import Keyring' || {
 echo "如果提示 libomp.dylib 缺失，请先安装 Homebrew libomp 后重试"; exit 1; }
"$uv" pip freeze --python "$py" > "$dest/installed.txt"
echo '研究服务就绪。Ollama 为独立可选服务，不会自动下载模型。'
