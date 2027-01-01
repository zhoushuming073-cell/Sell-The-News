"""Audit the active learned channel model using as-of prefixes, aligned OOS dates and date blocks."""

import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "reversal"))
from daily.run import bottom, DayMarket, HOME, read, days_closed, load, observe
from daily.floor import inputs, sequences, describe, outcomes, classify
from daily.bottom_fit import predict, restore
from daily.timing import targets, score, structure


def bootstrap(frame):
    stats = frame.groupby("i")[
        ["positive", "alert", "hit", "eligible", "old", "new", "paired", "oldN"]
    ].sum()
    stats = stats.reindex(range(stats.index.min(), stats.index.max() + 1), fill_value=0)
    n = len(stats)
    sums = stats.to_numpy()
    ix = np.random.default_rng(137).integers(0, n, (2000, (n + 9) // 10))
    sample = ((ix[:, :, None] + np.arange(10)) % n).reshape(2000, -1)[:, :n]
    pos, alerts, hits, total, old, new, paired, oldN = sums[sample].sum(1).T
    print(
        "selected minus pool, 95%",
        np.quantile(hits / alerts - pos / total, [0.025, 0.975]),
    )
    print(
        "top fifth difference vs legacy rating, 95%",
        np.quantile(new / paired - old / oldN, [0.025, 0.975]),
    )


def main():
    m = DayMarket()
    r = bottom.active(HOME)
    if not r or r["fp"] != m.fp:
        raise ValueError("模型或行情版本已变化")
    path = HOME / "bottom" / r["key"]
    days = days_closed(m, at=r["asof"])
    symbols = r["symbols"]
    assert not set(r["holdout"]).intersection(symbols + r["extra"])
    raw = load(m, symbols, days)
    cutoff = days[: len(days) - 9]
    short = load(m, symbols, cutoff)
    past = read(path / "oos.json")
    original = read(HOME / "timing" / read(HOME / "timing/active.json") / "oos.json")
    rows = []
    n = 0
    with np.load(path / "weights.npz") as stored:
        w = dict(stored)
    net = restore(w)
    for sym in symbols:
        f, _ = observe(raw[sym])
        f2, _ = observe(short[sym])
        ix, z, x = inputs(f)
        ii, zz, xx = inputs(f2)
        np.testing.assert_array_equal(ii, ix[ix < len(cutoff)])
        np.testing.assert_array_equal(z[: len(ii)], zz)
        np.testing.assert_array_equal(sequences(x, ii), sequences(xx, ii))
        if len(ii):
            # Use same weights on both prefixes to check invariance only, never to score historical forecasts.
            gate, edge = classify(w, zz[-1:])
            decisions = np.column_stack([gate, edge])
            np.testing.assert_allclose(
                predict(w, net, sequences(x, ii[-1:]), decisions),
                predict(w, net, sequences(xx, ii[-1:]), decisions),
                rtol=1e-6,
            )
            n += 1
        truth = outcomes(f)
        entry = targets(f)[:, 6]
        anchor = structure(f)
        for day, item in past.get(sym, {}).items():
            i = f.index.get_loc(day)
            b = describe(*item)
            if truth[i] < 0 or not b["setup"]:
                continue
            old = original.get(sym, {}).get(day)
            prev = score(f.iloc[i], anchor.iloc[i], old["p"])["buy"] if old else np.nan
            rows.append(
                (
                    sym,
                    i,
                    b["channel"],
                    b["alert"],
                    truth[i] == 0,
                    truth[i] == 2,
                    entry[i],
                    prev,
                    b["p"][0],
                )
            )
    print("prefix checks", n, "as of", cutoff[-1])
    df = pd.DataFrame(
        rows, columns="sym i channel alert positive risk entry previous p".split()
    )
    assert (
        len(df) == r["report"]["pool"]["n"]
        and df.alert.sum() == r["report"]["selected"]["n"]
    )
    df["hit"] = df.alert & df.positive
    df["eligible"] = 1
    valid = df.dropna(subset=["previous"])
    k = len(valid) // 5
    for name, key in [("old", "previous"), ("new", "p")]:
        keep = valid.nlargest(k, key)
        df[name] = df.index.isin(keep.index) & df.positive
    df["oldN"] = df.index.isin(valid.nlargest(k, "previous").index)
    df["paired"] = df.index.isin(valid.nlargest(k, "p").index)
    print("overall", len(df), df.alert.sum(), df.hit.sum(), df.positive.sum())
    for name, g in df.groupby("channel"):
        print(
            name,
            len(g),
            g.alert.sum(),
            g.positive.mean(),
            g[g.alert].positive.mean(),
            g.risk.mean(),
            g[g.alert].risk.mean(),
        )
    bootstrap(df)
    m.check()


if __name__ == "__main__":
    main()
