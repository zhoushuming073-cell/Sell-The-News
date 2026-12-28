"""Independent checks against the published SPY data and every stored cash ledger."""

import sqlite3
import json
import zlib
import os
import sys
from decimal import Decimal
from pathlib import Path
import _duckdb as duckdb

root = Path(os.environ["LAB_SOURCE"])
if (root / "US_Equities").exists():
    root = root / "US_Equities"
if (root / "parquet").exists():
    root = root / "parquet"
pub = duckdb.connect(":memory:")
db = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True)
rows = [json.loads(r[0]) for r in db.execute("select body from docs where kind='run'")]
assert (
    len(rows) == 1
    and rows[0]["name"] == "SPY 买入持有"
    and rows[0]["engine"].startswith("LEAN/")
)
checked = 0
for r in rows:
    assert r["status"] == "完成"
    x = json.loads(
        zlib.decompress(
            db.execute("select body from results where id=?", (r["id"],)).fetchone()[0]
        )
    )
    assert (
        abs(x["metrics"]["profit"] - x["days"][-1]["equity"] + r["config"]["capital"])
        < 1e-6
    )
    for day in x["days"]:
        checked += 1
        assert day["cash"] >= -1e-7
        assert all(h["qty"] > 0 for h in day["holdings"])
        assert (
            abs(
                day["cash"]
                + day["receivable"]
                + sum(h["price"] * h["qty"] for h in day["holdings"])
                - day["equity"]
            )
            < 1e-6
        )
    for o in x["orders"]:
        if o["status"] == "成交" and o["reason"] not in ("止盈", "止损"):
            assert o["signal"] < o["date"]
    if r["name"] != "SPY 买入持有":
        continue
    data = [str(p) for p in root.glob("daily_bars_raw/year=*/data_*.parquet")]
    prices = pub.execute(
        """select trade_date, open, close from read_parquet(?) where symbol='SPY'
        and trade_date between '2022-01-01' and '2025-12-31' order by trade_date""",
        [data],
    ).fetchall()
    divs = pub.execute(
        """select ex_date,rate from read_parquet(?) where symbol='SPY' and action_type='cash_dividend'
        and ex_date > '2022-01-04' and ex_date <= '2025-12-31'""",
        [str(root / "corporate_actions/corporate_actions.parquet")],
    ).fetchall()
    assert len(prices) == len(x["days"]) == 1003
    fills = [o for o in x["orders"] if o["status"] == "成交"]
    assert len(fills) == 1
    order = fills[0]
    assert (
        order["symbol"],
        order["signal"],
        order["date"],
        order["qty"],
        order["fill"],
        order["fee"],
    ) == ("SPY", "2022-01-03", "2022-01-04", 198, 479.22, 0)
    assert x["days"][0]["equity"] == 100000
    assert x["days"][0]["holdings"] == []
    assert x["metrics"]["count"] == 0 and not x["trades"]
    assert x["metrics"]["final"] == 145543.96
    assert abs(x["metrics"]["total"] - 0.4554396) < 1e-10
    print(
        "Fill",
        order["symbol"],
        order["signal"],
        order["date"],
        order["qty"],
        order["fill"],
    )
    print(
        "Final",
        x["metrics"]["final"],
        "Return",
        x["metrics"]["total"],
        "Fees",
        x["metrics"]["fees"],
    )
    qty = Decimal("95000") // Decimal(str(prices[0][2]))
    cash = Decimal("100000") - qty * Decimal(str(prices[1][1]))
    for (session, _, close), day in zip(prices[1:], x["days"][1:]):
        assert day["date"] == str(session)
        assert len(day["holdings"]) == 1 and day["holdings"][0]["qty"] == qty
        cash += sum(
            Decimal(str(rate)).quantize(Decimal("0.01")) * qty
            for d, rate in divs
            if str(d) == day["date"]
        )
        assert abs(float(cash) - day["cash"] - day["receivable"]) < 1e-6
        assert abs(float(cash + qty * Decimal(str(close))) - day["equity"]) < 1e-6
    print(
        "SPY independent check",
        len(prices),
        qty,
        cash,
        len(divs),
        cash + qty * Decimal(str(prices[-1][2])),
    )
print("Verified", len(rows), "runs and", checked, "daily accounts.")
