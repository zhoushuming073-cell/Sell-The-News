"""Cross-check the two default GUI runs against the sealed market and their own ledgers.

python tests/channels/reconcile.py MARKET.sqlite V18/report.json V19/report.json OUTPUT
Only writes the portable, read-only review files in OUTPUT. No manager calls.
"""

import argparse
import csv
import hashlib
import json
import math
import sqlite3
from collections import Counter
from contextlib import closing
from itertools import pairwise
from pathlib import Path
from statistics import fmean


def require(ok, detail):
    if not ok:
        raise ValueError(str(detail))


def same(a, b, key):
    require(math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-8), (key, a, b))


def summarize(dates, curve, start):
    peak = last = start
    worst = 0
    annual = {}
    for day, value in zip(dates, curve, strict=True):
        require(value > 0, day)
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
        annual.setdefault(day[:4], last)
        last = value
    ends = list(annual.values())[1:] + [last]
    years = {y: value / annual[y] - 1 for y, value in zip(annual, ends, strict=True)}
    same(math.prod(1 + v for v in years.values()), last / start, "compounding")
    return {
        "final": last,
        "total": last / start - 1,
        "drawdown": worst,
        "cagr": (last / start) ** (252 / len(dates)) - 1,
        "annual": years,
    }


def verify_model(db, model, report, dates, ledger):
    metrics = report["metrics"]
    aud = report["audit"]
    channel, execution = aud["channels"], aud["execution"]
    require(
        channel["scope"] == "market" and channel["priceAdjustment"] == "asof_raw", model
    )
    require(channel["maxCloseError"] < 0.00011, channel)
    require(channel["checkedRaw"] == channel["covered"] > 0, channel)
    require(execution["checkedPrices"] == execution["fills"], execution)
    real = [o for o in report["orders"] if o["status"] == "成交"]
    require(len(real) == execution["fills"], "inconsistent fills")
    days = report["days"]
    future = dict(pairwise(dates))
    first = "v" + model.replace(".", "") + "_first"
    entries = [o for o in real if o["kind"] == "channel"]
    require(
        len(entries) == channel["entered"] == execution["checkedOpenEntries"], model
    )
    require(len(entries) == len(report["trades"]) + metrics["openPositions"], model)
    reasons = Counter()
    for order in entries:
        t, s, factors = order["signal"], order["symbol"], order["factors"]
        key = (model, t, s)
        row = db.execute(
            "SELECT * FROM signals WHERE day=? AND symbol=?", (t, s)
        ).fetchone()
        require(row and row[first] and row["beta"] > 2, key)
        require(factors["model"] == model and order["phase"] == "open", key)
        require(future.get(t) == order["date"], key)
        require(row["known"] and row["known"] < t, key)
        if model == "1.8":
            score = 100 * row["v18_quality"]
            mid = row["v18_mid"] * math.exp(row["v18_slope"] / 39)
            require(score >= 50 and row["v18_pass"], key)
        else:
            score = min(row["v19_shape"], row["v19_entry"])
            low = row["v0_lo"] + (row["v0_lo"] - row["v0_lo0"]) / 39
            high = row["v0_hi"] + (row["v0_hi"] - row["v0_hi0"]) / 39
            mid = (low + high) / 2
            require(score >= 70 and row["v0_close_pos"] < 0.5, key)
        same(mid, factors["nextMiddle"], key)
        same(score, factors["score"], key)
        ledger.append(
            [
                model,
                t,
                s,
                row["asset_id"],
                row["v0"],
                score,
                row["beta"],
                mid,
                order["date"],
                order["fill"],
                order["qty"],
                order["fee"],
                row["close"],
            ]
        )
    for order in real:
        if order["qty"] < 0:
            reasons[order["reason"]] += 1
    stats = summarize(dates, [d["equity"] for d in days], metrics["capital"])
    stats["utilization"] = fmean(d["invested"] for d in days)
    stats["openUtilization"] = fmean(d["openInvested"] for d in days)
    stats["fees"] = math.fsum(o["fee"] for o in real)
    for trade in report["trades"]:
        cash_in = trade["qty"] * trade["exit"] + trade.get("splitCash", 0)
        cash_out = trade["entryQty"] * trade["entry"]
        same(
            cash_in - cash_out - trade["fee"] + trade["income"],
            trade["net"],
            trade["entryOrder"],
        )
        require(
            dates.index(trade["exitDate"]) - dates.index(trade["entryDate"]) + 1
            == trade["days"],
            trade["entryOrder"],
        )
    for name in set(stats) - {"annual"}:
        same(stats[name], metrics[name], (model, name))
    for key in [
        "count",
        "openPositions",
        "win",
        "payoff",
        "pf",
        "meanDays",
        "expectancy",
    ]:
        stats[key] = metrics[key]
    stats.update(
        entries=len(entries),
        exitsByOrder=dict(reasons),
        channel=channel,
        execution=execution,
    )
    return stats


def write_csv(dest, headers, rows):
    with dest.open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(headers)
        out.writerows(rows)


def verify_quotes(data, reports, entries):
    """Verify original session closes, native fills and non-stale marks in raw Parquet."""
    import duckdb

    rows = [(r[1], r[2], "signal", r[12]) for r in entries]
    for report in reports:
        require(report["metrics"]["slip"] == 0, "expects default zero slippage")
        for day in report["days"]:
            rows.extend(
                (day["date"], h.get("quoteSymbol", h["symbol"]), "mark", h["price"])
                for h in day["holdings"]
                if not h["stale"]
            )
        rows.extend(
            (o["date"], o.get("quoteSymbol", o["symbol"]), o["phase"], o["fill"])
            for o in report["orders"]
            if o["status"] == "成交"
        )
    files = [
        str(p)
        for year in sorted({r[0][:4] for r in rows})
        for p in (data / "daily_bars_raw" / ("year=" + year)).glob("data*.parquet")
    ]
    with duckdb.connect(config={"threads": 2}) as conn:
        conn.execute(
            "CREATE TEMP TABLE checks(day date,s varchar,phase varchar,price double)"
        )
        conn.executemany("insert into checks values (?,?,?,?)", rows)
        failures = conn.execute(
            """
            WITH bars AS (
                SELECT trade_date,symbol,round(open,4) op,round(close,4) cl,
                       round(high,4) hi,round(low,4) lo,volume FROM read_parquet(?)
                WHERE adjustment='raw' AND symbol IN (SELECT DISTINCT s FROM checks)
            )
            SELECT day,s,phase,price,op,cl,lo,hi FROM checks LEFT JOIN bars
              ON s=symbol AND day=trade_date
            WHERE COALESCE(volume,0)<=0 OR NOT COALESCE(CASE
                WHEN phase='open' THEN abs(op-price)<=0.00011
                WHEN phase IN ('close','signal','mark') THEN abs(cl-price)<=0.00011
                WHEN phase='range' THEN price BETWEEN lo-0.00011 AND hi+0.00011
                ELSE false END,false) LIMIT 5
            """,
            [files],
        ).fetchall()
        require(not failures, failures)
    return dict(Counter(r[2] for r in rows))


def reconcile(market, files, dest, parquet=None):
    reports = [json.loads(p.read_text()) for p in files]
    dates = [d["date"] for d in reports[0]["days"]]
    capital = reports[0]["metrics"]["capital"]
    spy = [d["bench"]["SPY"] for d in reports[0]["days"]]
    fingerprint = reports[0]["audit"]["channels"]["fingerprint"]
    require(dates == sorted(set(dates)) and spy[0] == capital, dates[:2])
    stats = {
        "range": [dates[0], dates[-1]],
        "capital": capital,
        "sessions": len(dates),
        "fingerprint": fingerprint,
        "SPY": summarize(dates, spy, capital),
    }
    entries = []
    with closing(
        sqlite3.connect(market.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        for model, report, path in zip(("1.8", "1.9"), reports, files, strict=True):
            require(dates == [d["date"] for d in report["days"]], "mismatched sessions")
            require(
                spy == [d["bench"]["SPY"] for d in report["days"]],
                "mismatched benchmarks",
            )
            require(
                report["metrics"]["capital"] == capital, "mismatched starting capital"
            )
            require(
                report["audit"]["channels"]["fingerprint"] == fingerprint,
                "market changed",
            )
            stats[model] = verify_model(db, model, report, dates, entries)
            stats[model]["report_sha256"] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    if parquet:
        stats["rawChecks"] = verify_quotes(parquet, reports, entries)
        print("raw prices", stats["rawChecks"])
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "results.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )
    write_csv(
        dest / "equity.csv",
        [
            "交易日",
            "1.8 净值",
            "1.9 净值",
            "SPY 净值",
            "1.8 开盘占用",
            "1.9 开盘占用",
            "1.8 收盘占用",
            "1.9 收盘占用",
        ],
        (
            [
                day,
                reports[0]["days"][i]["equity"],
                reports[1]["days"][i]["equity"],
                spy[i],
                *[
                    r["days"][i][s]
                    for s in ("openInvested", "invested")
                    for r in reports
                ],
            ]
            for i, day in enumerate(dates)
        ),
    )
    write_csv(
        dest / "entries.csv",
        [
            "版本",
            "信号日",
            "代码",
            "证券身份",
            "方向",
            "原始排序分",
            "信号日 Beta",
            "信号日估算次日中线",
            "成交日",
            "买价",
            "数量",
            "买入费用",
            "信号日收盘",
        ],
        entries,
    )
    write_csv(
        dest / "trades.csv",
        [
            "版本",
            "信号日",
            "代码",
            "入场日",
            "买价",
            "入场股数",
            "离场日",
            "卖价",
            "离场股数",
            "持仓交易日",
            "卖出原因",
            "交易费用",
            "已确认收入",
            "碎股现金",
            "净损益",
            "净收益率",
        ],
        (
            [
                version,
                t["signal"],
                t["symbol"],
                t["entryDate"],
                t["entry"],
                t["entryQty"],
                t["exitDate"],
                t["exit"],
                t["qty"],
                t["days"],
                t["sellReason"],
                t["fee"],
                t["income"],
                t.get("splitCash", 0),
                t["net"],
                t["ret"],
            ]
            for version, report in zip(("1.8", "1.9"), reports, strict=True)
            for t in report["trades"]
        ),
    )
    print(len(entries), "entries matched", len(dates), "sessions", fingerprint)
    for model in ("1.8", "1.9", "SPY"):
        row = stats[model]
        print(model, *(f"{row[k]:.2%}" for k in ("total", "cagr", "drawdown")))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("market", type=Path)
    p.add_argument("files", type=Path, nargs=2)
    p.add_argument("dest", type=Path)
    p.add_argument(
        "--parquet",
        type=Path,
        help="also compare signals, fills and marks with raw daily Parquet",
    )
    reconcile(**vars(p.parse_args()))
