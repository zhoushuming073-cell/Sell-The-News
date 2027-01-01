"""Exhaustive parity with the sealed desktop replay (never needed in the app)."""

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from channels.models import predict

root = Path(sys.argv[1]) / "results"
gold = (
    pd.read_parquet(root / "v7_signal_proof/signals.parquet")
    .set_index(["date", "symbol"])
    .sort_index()
)


def compare(got):
    got = got.sort_index()
    assert got.index.equals(gold.index)
    print(
        "counts",
        got.v0.value_counts().to_dict(),
        got[["v18_pass", "v18_signal", "v19_signal"]].sum().to_dict(),
    )
    for key in gold.columns:
        if key not in got:
            continue
        p = got[key]
        x = gold[key]
        if x.dtype.kind == "f":
            mask = ~((x - p).abs().le(1.0e-9) | (x.isna() & p.isna()))
            if mask.any():
                print(key, mask.sum(), pd.concat([x[mask], p[mask]], axis=1).head())
            np.testing.assert_allclose(p, x, rtol=0, atol=1.0e-9, equal_nan=True)
        else:
            pd.testing.assert_series_equal(x, p, check_dtype=False, check_exact=True)
    print("Verified", len(got), "rows")


if len(sys.argv) > 2:
    import sqlite3

    with sqlite3.connect(
        Path(sys.argv[2]).resolve().as_uri() + "?mode=ro", uri=True
    ) as con:
        got = pd.read_sql(
            "select * from signals where day between '2026-06-01' and '2026-12-31'", con
        ).rename(columns={"day": "date"})
    compare(got.set_index(["date", "symbol"]))
else:
    bars = pd.read_parquet(
        root
        / "frozen/v7_1_8/project/results/frozen/directional_v1/inputs/bars.parquet",
        filters=[("date", ">=", "2026-01-01")],
    )
    records = {}
    valid = []
    for s, g in bars.groupby("symbol"):
        x = g[["open", "high", "low", "close", "volume"]].values
        for i, d in enumerate(g.date):
            if d < "2026-06-01":
                continue
            if (
                i >= 59
                and g.session.iat[i] - g.session.iat[i - 59] == 59
                and np.all(x[i - 59 : i + 1] > 0)
            ):
                valid.append(((d, s), x[i - 59 : i + 1]))
    start = time.time()
    with threadpool_limits(1):
        for j in range(0, len(valid), 256):
            ids, x = zip(*valid[j : j + 256])
            records.update(zip(ids, predict(x)))
    print(len(records), time.time() - start, flush=True)
    frame = pd.DataFrame(
        [
            records.get(
                k,
                {"v0": "insufficient", "v18_pass": 0, "v18_signal": 0, "v19_signal": 0},
            )
            for k in gold.index
        ],
        index=gold.index,
    )
    compare(frame)
