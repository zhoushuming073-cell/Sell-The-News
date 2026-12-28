"""Optional, read-only acceptance check. Requires DuckDB Python only on the test machine."""

import json
import os
from pathlib import Path
from subprocess import check_output
import _duckdb as duckdb

root = Path(os.environ["MARKET_ROOT"])
db = duckdb.connect(":memory:")
output = check_output(
    ["bash", "scripts/test.sh", "local_sample", "--", "--ignored", "--nocapture"],
    text=True,
)
checked = 0
for line in output.splitlines():
    if not line.startswith("CHECK "):
        continue
    _, mode, ticker, period, record = line.split(" ", 4)
    data = json.loads(record)
    start, end = {
        "Day": ("2026-11-27", "2026-11-27"),
        "Week": ("2026-11-23", "2026-11-27"),
        "Month": ("2026-11-01", "2026-11-30"),
    }[period]
    path = root / "parquet" / ("daily_bars_" + mode) / "year=2026" / "data_0.parquet"
    rows = db.execute(
        """SELECT trade_date,open,high,low,close,volume FROM read_parquet(?)
                         WHERE symbol=? AND trade_date BETWEEN ? AND ? ORDER BY trade_date""",
        [str(path), ticker, start, end],
    ).fetchall()
    expected = dict(
        time=str(rows[-1][0]),
        open=rows[0][1],
        high=max(r[2] for r in rows),
        low=min(r[3] for r in rows),
        close=rows[-1][4],
        volume=sum(r[5] for r in rows),
        days=len(rows),
    )
    assert data == expected, (mode, ticker, period, data, expected)
    print("PASS", mode, ticker, period, data["time"], len(rows))
    checked += 1
assert checked == 27
