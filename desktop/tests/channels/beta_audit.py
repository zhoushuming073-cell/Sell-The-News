"""Re-estimate every available initial-signal beta, without calling the index builder.

The raw close matrix comes from the source, not the app's display cache. The
dated adjustment factors come from the exact archived signal generation.
"""

import json
import sqlite3
import sys
from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import duckdb
import numpy as np


def audit(market, parquet):
    with closing(
        sqlite3.connect(market.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    ) as db:
        sessions = [r[0] for r in db.execute("select day from sessions order by 1")]
        samples = list(
            db.execute(
                "select day,symbol,beta from signals where v18_first or v19_first order by day,symbol"
            )
        )
        factors = defaultdict(list)
        for symbol, known, ex, price in db.execute(
            "select symbol,known,ex,price from adjustments where price<>1 order by known,ex"
        ):
            if known < ex or price <= 0:
                raise ValueError((symbol, known, ex, price))
            factors[symbol].append((known, bisect_left(sessions, ex), price))
    symbols = sorted({s for _, s, b in samples if b is not None} | {"SPY"})
    lookup = {s: i for i, s in enumerate(symbols)}
    clock = {d: i for i, d in enumerate(sessions)}
    files = [
        str(p)
        for year in sorted({d[:4] for d in sessions})
        for p in (parquet / "daily_bars_raw" / ("year=" + year)).glob("data*.parquet")
    ]
    matrix = np.full((len(symbols), len(sessions)), np.nan)
    with duckdb.connect(config={"threads": 2}) as reader:
        reader.execute(
            "create temp table clock as select n-1 as col,d::date as trade_date from unnest(?) with ordinality as days(d,n)",
            [sessions],
        )
        reader.execute(
            "create temp table entities as select n-1 as idx,symbol from unnest(?) with ordinality as names(symbol,n)",
            [symbols],
        )
        reader.execute(
            """
            select idx,col,close from read_parquet(?)
            join entities using (symbol) join clock using (trade_date)
            where adjustment='raw'
        """,
            [files],
        )
        while len(frame := reader.fetch_df_chunk(128)):
            matrix[frame.idx, frame.col] = frame.close

    def period(symbol, t):
        start = t - 126
        if start < 0:
            raise ValueError("beta before warmup")
        values = matrix[lookup[symbol], start : t + 1].copy()
        for known, effective, factor in factors[symbol]:
            if known > sessions[t]:
                break
            if effective > start:
                values[: effective - start] *= factor
        return np.diff(values) / values[:-1]

    index = {}
    checked = high = missing = 0
    worst = 0
    for day, symbol, beta in samples:
        if beta is None:
            missing += 1
            continue
        t = clock[day]
        if t not in index:
            market_return = period("SPY", t)
            index[t] = np.column_stack((np.ones(126), market_return))
        expected = np.linalg.lstsq(index[t], period(symbol, t), rcond=None)[0][1]
        error = float(abs(expected - beta))
        if not error < 1e-8 or (beta > 2) != (expected > 2):
            raise ValueError((day, symbol, beta, expected))
        checked += 1
        high += int(expected > 2)
        worst = max(worst, error)
    return {
        "initial": len(samples),
        "available": checked,
        "betaAboveTwo": high,
        "unavailable": missing,
        "maxAbsError": worst,
    }


if __name__ == "__main__":
    print(json.dumps(audit(*map(Path, sys.argv[1:])), indent=2))
