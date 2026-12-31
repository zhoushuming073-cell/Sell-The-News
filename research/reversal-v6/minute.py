"""Point-in-time intraday inputs, supervised labels and cooldown grouping."""

import numpy as np
import pandas as pd
import torch

K = [3, 6, 12, 24, 36, 60]


class Intraday:
    def __init__(self, market):
        D, B, nb, names = market.D, market.B, market.nb, market.names
        ns, T = D.shape[:2]
        self.D, self.B, self.nb, self.names = D, B, nb, names
        self.QQ = names.index("QQQ")
        self.SP = names.index("SPY")

        def daily(k):
            return pd.DataFrame(D[:, :, k].T)

        close = daily(3)
        vol = np.log(close).diff().rolling(20).std().T.values
        dvol = daily(4).rolling(20).median().T.values
        dret = (np.log(close).diff(5)).T.values
        mx20 = daily(1).rolling(20).max().T.values
        goodOpen = np.abs(B[:, :, 0, 0] / D[:, :, 0] - 1) <= 0.015
        prefix = np.logical_and.accumulate(np.isfinite(B[:, :, :, 0]), axis=2)
        complete = (
            np.take_along_axis(
                prefix, np.broadcast_to((nb - 1)[None, :, None], (ns, T, 1)), axis=2
            )[:, :, 0]
            & goodOpen
        )

        self.vol, self.dvol, self.dret, self.mx20 = vol, dvol, dret, mx20
        self.prefix, self.complete, self.goodOpen = prefix, complete, goodOpen

    def features(self, s, i, d, k):
        B, D, nb, QQ, SP = self.B, self.D, self.nb, self.QQ, self.SP
        vol, dvol, dret, mx20 = self.vol, self.dvol, self.dret, self.mx20
        # completed bars 0..k-1 only. d = observation day, i = signal day
        assert k in K and np.all((d > i) & (d <= i + 3)) and (nb[d] > k + 1).all()
        o, h, l, c, v, w = np.moveaxis(B[s, d, :k], -1, 0)
        last = c[:, -1]
        pc = D[s, d - 1, 3]
        anchor = D[s, i, 3]
        op = o[:, 0]
        hmax = h.max(1)
        lmin = l.min(1)
        qty = v.sum(1)
        vwap = (v * w).sum(1) / qty
        n = min(k, 12)
        seq = np.zeros((len(i), 12, 10), "f")
        prev = np.concatenate([o[:, :1], c[:, :-1]], 1)

        def change(b):
            market = B[b, d, :k, 3]
            st = B[b, d, 0, 0]
            return np.log(market / np.column_stack([st, market[:, :-1]])), np.log(
                market[:, -1] / st
            )

        spy, sm = change(SP)
        qq, qm = change(QQ)
        mat = np.stack(
            [100 * np.log(px / prev) for px in [o, h, l, c]]
            + [
                np.log(v / (dvol[s, d - 1, None] / 78)),
                100 * np.log(c / w),
                100 * spy,
                100 * qq,
                100 * np.log(c / op[:, None]),
                np.ones_like(v),
            ],
            2,
        )
        seq[:, -n:, :] = clean(mat[:, -n:])
        z = np.column_stack(
            [
                np.log(op / pc) * 20,
                np.log(op / anchor) * 20,
                np.log(last / anchor) * 20,
                np.log(last / op) * 25,
                np.log(last / lmin) * 25,
                np.log(last / hmax) * 25,
                np.log(last / vwap) * 50,
                np.log(hmax / lmin) * 20,
                (last - lmin) / np.maximum(hmax - lmin, 1e-7),
                np.log(qty / (dvol[s, d - 1] * k / 78)),
                np.log(last / c[:, -min(4, k)]) * 50,
                sm * 50,
                qm * 50,
                (np.log(last / op) - qm) * 40,
                vol[s, d - 1] * 25,
                dret[s, d - 1] * 10,
                np.log(pc / mx20[s, d - 1]) * 6,
                vol[s, i] * 25,
                dret[s, i] * 10,
                np.log(anchor / mx20[s, i]) * 6,
                (d - i - 1),
                np.full(len(i), k / 78),
                np.sqrt((np.log(c / prev) ** 2).sum(1)) * 25,
                (np.sign(c - o) * v).sum(1) / qty,
            ]
        )
        return seq, clean(z)

    def available(self, s, d, k):
        nb, QQ, SP = self.nb, self.QQ, self.SP
        prefix, goodOpen = self.prefix, self.goodOpen
        return (
            (nb[d] > k + 1)
            & prefix[s, d, k - 1]
            & goodOpen[s, d]
            & prefix[QQ, d, k - 1]
            & prefix[SP, d, k - 1]
            & goodOpen[QQ, d]
            & goodOpen[SP, d]
        )

    def labels(self, s, i, d, k):
        B, D = self.B, self.D
        # Training only. Empty or missing paths are never negative labels.
        px = B[s, d, k + 1, 0]
        late = B[s, d, k + 1 :, :]
        h = np.nanmax(late[:, :, 1], 1)
        l = np.nanmin(late[:, :, 2], 1)
        future = i[:, None] + np.arange(1, 11)
        H = D[s[:, None], future, 1]
        L = D[s[:, None], future, 2]
        H = np.where(
            future < d[:, None], -np.inf, np.where(future == d[:, None], h[:, None], H)
        )
        L = np.where(
            future < d[:, None], np.inf, np.where(future == d[:, None], l[:, None], L)
        )

        def first(a):
            return np.where(a.any(1), a.argmax(1) + 1, 11)

        up = first(H >= px[:, None] * 1.05 - 1e-9)
        dn = first(L <= px[:, None] * 0.95 + 1e-9)
        # Same-day ties on entry day use intraday order. Same bar stays unknown.
        tied = (up == dn) & (up == d - i)
        u = (late[:, :, 1] >= px[:, None] * 1.05 - 1e-9).argmax(1)
        v = (late[:, :, 2] <= px[:, None] * 0.95 + 1e-9).argmax(1)
        order = np.select(
            [(up < dn) | (tied & (u < v)), (up > dn) | (tied & (u > v)), up == 11],
            [0, 1, 3],
            default=2,
        )
        hmax = H.max(1) / px
        return np.column_stack(
            [
                order,
                up <= 10,
                dn <= 10,
                hmax >= 1.1 - 1e-12,
                h / px >= 1.02,
                l / px <= 0.98,
                (D[s, i + 10, 3] > px),
            ]
        ).astype("f")

    def train_data(self):
        D, complete = self.D, self.complete
        ns, T = D.shape[:2]
        # Sample one of the three monitoring days per daily origin. Every eligible bar has forward targets.
        rows = []

        for stock in range(ns):
            valid = pd.Series(D[stock, :, 3]).rolling(61).count().eq(61).values
            i = np.flatnonzero(valid)
            i = i[i + 10 < T]
            i = i[np.isfinite(D[stock, i[:, None] + np.arange(1, 11), 3]).all(1)]
            day = i + np.random.default_rng(641 + stock).integers(1, 4, len(i))
            for k in K:
                keep = self.available(stock, day, k) & complete[stock, day]
                j = i[keep]
                d = day[keep]
                s = np.full(len(j), stock)
                if not len(j):
                    continue
                seq, z = self.features(s, j, d, k)
                y = self.labels(s, j, d, k)
                rows.append((np.column_stack([s, j, d, np.full(len(j), k)]), seq, z, y))
        if not rows:
            raise ValueError("No complete intraday training paths")
        pack = [np.concatenate(v) for v in zip(*rows)]
        return pack[0], *[torch.from_numpy(x) for x in pack[1:]]


def clean(a):
    return np.nan_to_num(a, nan=0, posinf=8, neginf=-8).clip(-8, 8).astype("f")


def episodes(frame, key):
    first = []
    counts = {}
    for s, grp in frame[frame[key]].groupby("sym"):
        last = -100
        for j, r in grp.iterrows():
            if r.i > last + 10:
                first.append(j)
                last = r.i
                root = j
                counts[root] = 0
            counts[root] += 1
    out = frame.loc[sorted(first)].copy()
    out["repeats"] = out.index.map(counts) - 1
    return out
