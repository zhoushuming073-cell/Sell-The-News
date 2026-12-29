"""Installed runtime diagnostics. Optional inference writes an analysis for a cached report."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

root = Path.home() / "Library/Application Support/com.sellthenews.desktop/Research"
script = Path(__file__).resolve().parents[1] / "research/service.py"
python = root / "venv/bin/python"


def send(**request):
    proc = subprocess.run(
        [python, "-IB", script, root],
        input=json.dumps({"input": request, "files": {}}),
        capture_output=True,
        text=True,
        timeout=480,
    )
    if proc.returncode:
        sys.exit("研究服务异常退出，请检查 Python 和依赖")
    payload = json.loads(proc.stdout)
    if not payload["ok"]:
        sys.exit(payload["error"])
    return payload["data"]


def main():
    parser = argparse.ArgumentParser(description="检查 Sell the News 本机研究环境")
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument(
        "--analyze",
        metavar="MODEL",
        help="可选。分析最近一份已缓存的 10-Q，成功后保存一条模型记录",
    )
    args = parser.parse_args()
    if not python.is_file():
        sys.exit("请先运行 bash scripts/install-research.sh")
    status = send(op="models")
    print("Ollama", status)
    panel = send(op="view", symbol=args.symbol)
    print(
        "SEC",
        len(panel["sec"]),
        "ALFRED",
        sum(bool(x) for x in panel["macro"].values()),
        "FRED preview",
        len(panel["preview"]),
    )
    if not args.analyze:
        return
    if args.analyze not in status["models"]:
        sys.exit("未发现所选本地模型，请检查 Ollama")
    filing = next((row for row in panel["sec"] if row["data"]["form"] == "10-Q"), None)
    if not filing:
        sys.exit("请先在客户端同步该企业的 10-Q")
    print("申报编号", filing["ref"], flush=True)
    start = time.monotonic()
    send(op="ai", model=args.analyze, symbol=args.symbol, filing=filing["id"])
    print(
        "结构与证据编号通过，耗时 %.1f 秒。请在文本分析页检查语义。"
        % (time.monotonic() - start)
    )


if __name__ == "__main__":
    main()
