"""Recheck feature prefixes, replay scores and high/low spreads without fitting."""

import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "reversal"))
from daily.run import phase, HOME, read, DayMarket, days_closed, load, observe
from daily.timing import inputs, targets, score


def compare(group, pred, truth, label, quantiles):
    b = group[group[truth] >= 0]
    if b.empty:
        return
    low, high = b[pred].quantile([0.2, 0.8]) if quantiles else (24, 60)
    date = b.day
    y = b[truth]
    a = b[pred] <= low
    z = b[pred] >= high
    if not a.any() or not z.any():
        return
    print(
        label,
        len(y),
        "base",
        round(y.mean(), 4),
        "low",
        a.sum(),
        round(y[a].mean(), 4),
        "high",
        z.sum(),
        round(y[z].mean(), 4),
    )
    # Keep all names on a day together, preserving clustered and overlapping labels.
    grouped = (
        pd.DataFrame(dict(low=a * y, ln=a, high=z * y, hn=z))
        .groupby(date)
        .sum()
        .to_numpy(dtype=float)
    )
    n = len(grouped)
    ix = np.random.default_rng(731).integers(0, n, (2000, (n + 9) // 10))
    rows = ((ix[:, :, None] + np.arange(10)) % n).reshape(2000, -1)[:, :n]
    l, ln, h, hn = grouped[rows].sum(1).T
    valid = (hn > 0) & (ln > 0)
    if valid.any():
        print(
            "high-low 95%",
            np.quantile(
                (h[valid] / hn[valid] - l[valid] / ln[valid]), [0.025, 0.975]
            ).round(4),
        )


def main(cut=None):
    m = DayMarket()
    r = phase.active(HOME)
    if not r or m.fp != r["fp"]:
        raise SystemExit("模型或市场数据已变动，无法复现原实验")
    days = days_closed(m, at=r["asof"])
    dd = days[: days.index(cut) + 1] if cut else days[:-10]
    print(r["key"], dd[-1])
    o = read(HOME / "timing" / r["key"] / "oos.json")
    a = load(m, list(o), days)
    part = load(m, list(o), dd)
    records = []
    n = 0
    for s in o:
        f, x = observe(a[s])
        z, an = inputs(f, x)
        y = targets(f)
        f2, x2 = observe(part[s])
        z2, an2 = inputs(f2, x2)
        np.testing.assert_array_equal(z[: len(dd)], z2)
        pd.testing.assert_frame_equal(an.iloc[: len(dd)], an2)
        if dd[-1] in o[s]:
            pp = o[s][dd[-1]]["p"]
            if score(f.loc[dd[-1]], an.loc[dd[-1]], pp) != score(
                f2.iloc[-1], an2.iloc[-1], pp
            ):
                raise AssertionError(s)
            n += 1
        ix = f.index.get_indexer(list(o[s]))
        if (ix < 0).any():
            raise AssertionError(s)
        for idx, p in zip(ix, o[s].values()):
            row = f.iloc[idx]
            v = score(row, an.iloc[idx], p["p"])
            records.append(
                [
                    f.index[idx],
                    row.channel,
                    *p["p"][12:14],
                    *y[idx, 4:8],
                    v["buy"],
                    v["sell"],
                    row.state,
                    v["mode"],
                    v["streak"],
                ]
            )
    m.check()
    print("prefix features", len(o), "scores", n)
    df = pd.DataFrame(
        records,
        columns="day channel stabilize reverse stop turn up down buy sell state mode streak".split(),
    )
    down = df[df.channel == "下行通道"]
    compare(down, "stabilize", "stop", "3d stabilize", True)
    compare(down, "reverse", "turn", "5d reversal", True)
    compare(df, "buy", "up", "buy", False)
    compare(df, "sell", "down", "sell", False)
    for label, mask in [
        *(
            (name, df["mode"] == name)
            for name in ("调整未确认", "支撑观察", "破位警戒", "收复支撑")
        ),
        *((name, df.state == name) for name in ("阶段反弹", "止跌确认", "局部反转")),
        ("连涨三日", df.streak == 3),
        ("连涨四日", df.streak == 4),
        ("连涨至少五日", df.streak >= 5),
    ]:
        g = df[mask]
        print(
            label,
            len(g),
            g.buy.median(),
            g.sell.median(),
            round(g[g.up >= 0].up.mean() * 100, 2),
            round(g[g.down >= 0].down.mean() * 100, 2),
        )


if __name__ == "__main__":
    main(*sys.argv[1:])
