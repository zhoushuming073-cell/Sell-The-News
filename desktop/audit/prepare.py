"""Convert only the audited symbols from local raw Parquet to LEAN daily data."""

from pathlib import Path
from decimal import Decimal
from zipfile import ZipFile, ZIP_DEFLATED
import json, os
import _duckdb as sql

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".tools/lean"


def sources():
    p = Path(
        (Path.home() / "Library/Application Support/com.sellthenews.desktop/source")
        .read_text()
        .strip()
    )
    if (p / "US_Equities").is_dir():
        p = p / "US_Equities"
    if (p / "parquet").is_dir():
        p = p / "parquet"
    files = {
        m: [
            str(f)
            for f in sorted((p / ("daily_bars_" + m)).glob("year=*/data_*.parquet"))
        ]
        for m in ("raw", "split", "all")
    }
    for key, name in [
        ("actions", "corporate_actions/corporate_actions"),
        ("calendar", "calendar/us_trading_calendar"),
        ("master", "security_master/current"),
    ]:
        files[key] = [str(p / (name + ".parquet"))]
    return files


def prepare():
    files = sources()
    base = WORK / "Data/equity/usa"
    for sub in ["daily", "factor_files", "map_files"]:
        (base / sub).mkdir(parents=True, exist_ok=True)
    db = sql.connect(":memory:")
    for s in ["SPY", "NVDA"]:
        rows = db.execute(
            """select trade_date,open,high,low,close,volume from read_parquet(?) where symbol=?
           and trade_date between '2021-12-30' and '2025-12-31' order by trade_date""",
            [files["raw"], s],
        ).fetchall()
        assert len(rows) == len(set(x[0] for x in rows)) == 1005
        lines = []
        for d, *nums, vol in rows:
            values = [Decimal(str(v)) * 10000 for v in nums]
            assert all(x == int(x) for x in values)
            lines.append(
                d.strftime("%Y%m%d 00:00")
                + ","
                + ",".join(str(int(n)) for n in values)
                + ","
                + str(int(vol))
            )
        with ZipFile(base / "daily" / (s.lower() + ".zip"), "w", ZIP_DEFLATED) as z:
            z.writestr(s.lower() + ".csv", "\n".join(lines) + "\n")
        (base / "map_files" / (s.lower() + ".csv")).write_text(
            "19990101," + s.lower() + ",Q\n20501231," + s.lower() + ",Q\n"
        )
        actions = db.execute(
            """select ex_date,action_type,rate,new_rate,old_rate from read_parquet(?)
            where symbol=? and ex_date between '2022-01-01' and '2025-12-31' order by ex_date desc""",
            [files["actions"], s],
        ).fetchall()
        pf = sf = Decimal(1)
        factors = ["20501231,1,1,0"]
        for day, kind, rate, new, old in actions:
            ix = next(i for i, row in enumerate(rows) if str(row[0]) == day)
            prev = rows[ix - 1]
            close = Decimal(str(prev[4]))
            if kind == "cash_dividend":
                pf *= 1 - Decimal(str(rate)) / close
            elif kind == "forward_split":
                sf *= Decimal(str(old)) / Decimal(str(new))
            else:
                raise ValueError(kind)
            factors.append(f"{prev[0]:%Y%m%d},{pf:.20f},{sf:.10f},{close}")
        factors.append(f"19990101,{pf:.20f},{sf:.10f},0")
        (base / "factor_files" / (s.lower() + ".csv")).write_text(
            "\n".join(reversed(factors)) + "\n"
        )
        print(s, len(rows), len(actions))
    out = WORK / "run"
    out.mkdir(exist_ok=True)
    config = dict()
    for line in (WORK / "Launcher/config.json").read_text().splitlines():
        line = line.strip()
        if not line.startswith('"'):
            continue
        k = line.split('"')[1]
        if k in (
            "log-handler",
            "messaging-handler",
            "job-queue-handler",
            "api-handler",
            "map-file-provider",
            "factor-file-provider",
            "data-provider",
            "data-channel-provider",
            "data-aggregator",
            "object-store",
            "setup-handler",
            "result-handler",
            "data-feed-handler",
            "real-time-handler",
            "history-provider",
            "transaction-handler",
        ):
            if k not in config:
                config.update(json.loads("{" + line.rstrip(",") + "}"))
    config.update(
        {
            "algorithm-type-name": "IndependentAlgorithm",
            "algorithm-language": "CSharp",
            "algorithm-location": "NativeAudit.dll",
            "live-mode": False,
            "data-folder": "../Data/",
            "results-destination-folder": "./results",
            "close-automatically": True,
            "show-missing-data-logs": True,
            "transaction-log": "",
            "job-user-id": "0",
            "api-access-token": "",
            "debugging": False,
            "lean-manager-type": "LocalLeanManager",
        }
    )
    (out / "config.json").write_text(json.dumps(config, indent=2))


if __name__ == "__main__":
    prepare()
