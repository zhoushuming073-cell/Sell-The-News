"""Prepare local data in a job-private directory, then replace this process with LEAN."""

import json
import os
import sys
import shutil
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lab"))
from settings import validate
from strategy import inspect
from feed import Feed
from convert import convert


def send(**values):
    print("@STN " + json.dumps(values, ensure_ascii=False), flush=True)


def prepare(job):
    cfg = job["config"] = validate(job["config"])
    check = inspect(job["project"])
    if check["issues"]:
        raise ValueError(check["issues"][0]["message"])
    job["native"] = check["native"]
    cfg["params"] = {**check["params"], **cfg["params"]}
    asof = (
        job.get("channelSnapshot", {}).get("index", {}).get("priceAdjustment")
        == "asof_raw"
    )
    feed = Feed(job["files"], cfg, asof=asof)
    if job.get("fingerprint") and feed.fingerprint != job["fingerprint"]:
        raise ValueError("排队后行情变化，请重试")
    job["fingerprint"] = feed.fingerprint
    base = ROOT / "lean"
    cfgfile = json.loads((base / "defaults.json").read_text())
    cfgfile.update(
        {
            "algorithm-location": str(Path("Main.py").resolve()),
            "plugin-directory": str(base),
            "parameters": {k: str(v) for k, v in cfg["params"].items() if v != ""},
        }
    )
    Path("results").mkdir()
    for folder, name in [
        ("market-hours", "market-hours-database.json"),
        ("symbol-properties", "symbol-properties-database.csv"),
    ]:
        sub = Path("Data", folder)
        sub.mkdir(parents=True)
        shutil.copyfile(base / name, sub / name)
        if folder == "market-hours":
            # Current and legacy LEAN launchers use different filenames.
            shutil.copyfile(base / name, sub / "market-hours.json")
    if cfg["fractional"]:
        p = Path("Data/symbol-properties/symbol-properties-database.csv")
        lines = p.read_text().splitlines()
        for i, line in enumerate(lines):
            row = line.split(",")
            if row[:3] == ["usa", "[*]", "equity"]:
                row[7] = "0.000001"
                lines[i] = ",".join(row)
        p.write_text("\n".join(lines) + "\n")
    send(progress=0.002, date="", detail="准备 LEAN 日线、代码映射与复权因子")
    if check["native"]:
        from datetime import date, timedelta

        # Supply history for native indicators without extending the measured period.
        first = feed.db.execute(
            "SELECT min(trade_date)::VARCHAR FROM read_parquet(?)",
            [job["files"]["calendar"]],
        ).fetchone()[0]
        start = max(
            first, (date.fromisoformat(cfg["start"]) - timedelta(days=400)).isoformat()
        )
        if start < cfg["start"]:
            feed.db.close()
            feed = Feed(job["files"], dict(cfg, start=start))
    feed.export = True
    convert(feed, send)
    Path("job.json").write_text(json.dumps(job, ensure_ascii=False, allow_nan=False))
    Path("config.json").write_text(json.dumps(cfgfile))
    shutil.copyfile(ROOT / "lab/entry.py", "Main.py")
    send(progress=0.19, date="", detail="加载 Apple Silicon LEAN · Python")
    env = dict(
        LANG="en_US.UTF-8",
        HOME=os.getcwd(),
        TMPDIR=os.getcwd() + "/",
        DOTNET_ROOT=str(ROOT / "dotnet"),
        DOTNET_EnableDiagnostics="0",
        DOTNET_CLI_TELEMETRY_OPTOUT="1",
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNET_PYDLL=str(ROOT / "runtime/lib/libpython3.13.dylib"),
        PYTHONHOME=str(ROOT / "runtime"),
        PYTHONPATH=os.pathsep.join(map(str, [base, ROOT / "lab", Path.cwd()])),
    )
    exe = str(ROOT / "dotnet/dotnet")
    os.execve(exe, [exe, str(base / "ResearchLean.dll")], env)


if __name__ == "__main__":
    try:
        prepare(json.load(sys.stdin))
    except BaseException:
        send(error=traceback.format_exc(limit=6)[-3000:])
        sys.exit(1)
