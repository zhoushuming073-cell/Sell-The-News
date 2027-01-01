import numpy as np
from engine import Paths


def vector(v):
    c = v.c.to_numpy()
    r = np.diff(np.log(c), prepend=np.log(c[0]))
    return np.c_[r, (v.h - v.l) / v.c, np.log1p(v.v)]


def norm(a):
    return (a - a.mean(axis=-2, keepdims=True)) / np.maximum(
        a.std(axis=-2, keepdims=True), 1e-7
    )


def dtw(x, y, band=10):
    prev = np.full(len(y) + 1, np.inf)
    prev[0] = 0
    for i, point in enumerate(x):
        lo = max(0, i - band)
        hi = min(len(y), i + band + 1)
        row = np.full_like(prev, np.inf)
        cost = np.square(y[lo:hi] - point).sum(1)
        for j, c in enumerate(cost, lo + 1):
            row[j] = c + min(row[j - 1], prev[j], prev[j - 1])
        prev = row
    return float(np.sqrt(prev[-1] / len(x)))


def path(v, i, j):
    prices = v.c.to_numpy()[i:j]
    return ((prices / prices[0] - 1) * 100).round(4).tolist()


def neighbors(m, tab, sym, at, length, method, encoder=None):
    v = tab[sym][0]
    q = int(v.stamp.searchsorted(at, side="right"))
    if q < length or v.slot.iloc[q - 1] - v.slot.iloc[q - length] != length - 1:
        raise ValueError("查询区间缺柱或不足，请缩短窗口")
    start = v.stamp.iloc[q - length]
    target = norm(vector(v.iloc[q - length : q]))
    query = path(v, q - length, q)
    items = []
    all_y = []
    raw = 0
    for s, (g, _, _) in tab.items():
        if len(g) < length:
            continue
        g = g[g.stamp < start].reset_index(drop=True)
        if len(g) < length:
            continue
        f = vector(g)
        paths = Paths(m, g)
        candidates = []
        for j in range(length - 1, len(g), 1 if method == "profile" else 6):
            if (
                paths.slot[j] - paths.slot[j - length + 1] != length - 1
                or paths.segment[j] != paths.segment[j - length + 1]
            ):
                continue
            lab = paths.label({"j": j, "lo": 0})
            if lab.get("status") != "确定" or "5" not in lab:
                continue
            raw += 1
            all_y.append(lab["y"])
            candidates.append((j, lab))
        ranked = []
        if method == "TCN":
            import models

            seq = models.raw(g)
            qv = models.infer(encoder, None, models.raw(v)[None, q - length : q], True)
        for a in range(0, len(candidates), 128):
            sub = candidates[a : a + 128]
            idx = np.array([j for j, l in sub])[:, None] + np.arange(1 - length, 1)
            if method == "TCN":
                dist = np.linalg.norm(
                    models.infer(encoder, None, seq[idx], True) - qv, axis=1
                )
            else:
                z = f[idx]
                z[:, 0, 0] = 0
                dist = np.sqrt(np.mean((norm(z) - target) ** 2, axis=(1, 2)))
            ranked.extend((float(d), j, l) for d, (j, l) in zip(dist, sub))
        for distance, j, lab in sorted(ranked)[:32]:
            if method == "dtw":
                block = f[j - length + 1 : j + 1].copy()
                block[0, 0] = 0
                distance = dtw(target, norm(block))
            end = int(g.stamp.searchsorted(lab["5"]["end"]))
            items.append(
                dict(
                    symbol=s,
                    at=g.stamp.iloc[j],
                    start=g.stamp.iloc[j - length + 1],
                    until=lab["5"]["end"],
                    distance=distance,
                    y=lab["y"],
                    ret=lab["5"]["ret"],
                    match=path(g, j - length + 1, j + 1),
                    after=path(g, j, end + 1),
                )
            )
    chosen = []
    for it in sorted(items, key=lambda k: k["distance"]):
        if not any(
            z["symbol"] == it["symbol"]
            and not (z["until"] < it["start"] or it["until"] < z["start"])
            for z in chosen
        ):
            chosen.append(it)
        if len(chosen) == 12:
            break
    return dict(
        query=query,
        items=chosen,
        raw=raw,
        base=all_y.count(0) / raw if raw else None,
        quantiles=np.quantile([r["ret"] for r in chosen], [0.1, 0.5, 0.9]).tolist()
        if chosen
        else [],
    )
