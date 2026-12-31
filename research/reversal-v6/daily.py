"""Daily channel, factor residuals and trailing outcomes."""

import numpy as np
import pandas as pd
import torch


def make(days, assets, names):
    def channels(a):
        price = np.log(a[["o", "h", "l", "c"]].values)
        vol = np.log(a.v.values)
        shift = np.r_[np.nan, price[:-1, 3]]
        return price, vol, price - shift[:, None]

    spy = channels(assets["SPY"])[2]
    rows = []
    for s in sorted(names):
        a = assets[s]
        o, h, l, c = (a[k].to_numpy() for k in ("o", "h", "l", "c"))
        price, vol, move = channels(a)
        i = np.flatnonzero(a.c.rolling(61).count().eq(61))
        if not len(i):
            continue
        idx = i[:, None] + np.arange(-60, 1)
        window = price[idx]
        hist = window[:, :60]
        mu = hist[:, :, 3].mean(1)
        sigma = hist[:, :, 3].std(1).clip(0.001)
        norm = (window - mu[:, None, None]) / sigma[:, None, None]
        vv = vol[idx]
        vv = vv - vv.mean(1, keepdims=True)
        rel = move[idx].copy()
        rel[:, 0] = 0
        sp = spy[idx].copy()
        sp[:, 0] = 0
        seq = np.concatenate((rel * 25, vv[:, :, None], np.nan_to_num(sp) * 50), axis=2)
        seq = seq.clip(-8, 8)
        # Only previous 60 bars feed the rail encoder. Absolute scale preserved in the return sequence.
        feat = np.column_stack(
            (np.log(sigma), norm[:, 60, :], np.log(c[i] / c[i - 1]) * 25)
        )
        daily = pd.Series(move[:, 3]).rolling(20).std().to_numpy()[i]
        fwd = i[:, None] + np.arange(1, 11)

        def take(series, fwd=fwd):
            return np.r_[series, np.full(10, np.nan)][fwd]

        hi = take(h)
        lo = take(l)
        op = take(o)[:, 0]
        end = take(c)[:, -1]
        five = hi[:, :5].max(1) / op - 1
        ten = hi.max(1) / op - 1
        risk = lo.min(1) / op - 1
        trough = np.log(lo[:, :5].min(1) / c[i])

        def bucket(r):
            return (r >= 0.05 - 1e-12).astype(int) + (r >= 0.10 - 1e-12)

        a5 = bucket(five)
        a10 = bucket(ten)
        y = np.select([a5 == 0, a5 == 1], [a10, a10 + 2], default=5)
        y[~np.isfinite(ten + risk + end)] = -1
        dist = np.log(l[idx] / c[i, None])
        # Attention target is a historical price, never the future low itself.
        nearest = np.where(dist <= 0, np.abs(dist - trough[:, None]), np.inf).argmin(1)
        tags = pd.DataFrame(
            {
                "sym": s,
                "day": np.asarray(days)[i],
                "i": i,
                "mean": mu,
                "scale": sigma,
                "vol": daily,
                "low": l[i],
                "close": c[i],
                "factor": a.factor.values[i],
                "open": op,
                "peak5": five,
                "peak10": ten,
                "worst": risk,
                "finish": end / op - 1,
                "trough": trough,
                "y": y,
                "near": nearest,
            }
        )
        rows.append((tags, seq, norm, feat, dist))
    df = pd.concat([r[0] for r in rows], ignore_index=True)
    arrays = [np.concatenate([r[k] for r in rows]).astype("f") for k in range(1, 5)]
    assert all(np.isfinite(x).all() for x in arrays)
    return df, *arrays


factor_names = ["SPY", "QQQ", "SOXX", "XBI", "IEF", "VIXY"]


def regress(ret, factors, s):
    # For close i residual use only i-60 ... i-1 for the regression.
    y = ret.values
    x = factors.to_numpy(copy=True)
    if s in factor_names:
        x[:, factor_names.index(s)] = 0
    count = len(x)
    d = np.arange(count)[:, None] - np.arange(60, 0, -1)
    xx = x[d.clip(min=0)]
    yy = y[d.clip(min=0)]
    valid = (d >= 0) & np.isfinite(yy) & np.isfinite(xx).all(2)
    n = valid.sum(1).clip(min=1)
    xx = np.where(valid[:, :, None], xx, 0.0)
    yy = np.where(valid, yy, 0.0)
    xm = xx.sum(1) / n[:, None]
    ym = yy.sum(1) / n
    centered = np.where(valid[:, :, None], xx - xm[:, None, :], 0.0)
    scale = np.sqrt((centered**2).sum(1) / n[:, None]).clip(1e-7)
    design = centered / scale[:, None, :]
    target = np.where(valid, yy - ym[:, None], 0.0)
    trans = design.transpose(0, 2, 1)
    b = (
        np.linalg.solve(
            trans @ design + 6 * np.eye(x.shape[1]), trans @ target[..., None]
        )[:, :, 0]
        / scale
    )
    ok = n >= 30
    b[~ok] = 0
    intercept = np.where(ok, ym - (b * xm).sum(1), 0)
    fitted = (x * b).sum(1) + intercept
    return b, intercept, fitted, ok


def events(a, i):
    k = i[:, None] + np.arange(1, 11)

    def forward(key):
        return np.r_[a[key].values, np.full(10, np.nan)][k]

    op = forward("o")
    hh = forward("h")
    ll = forward("l")
    out = {}
    win = []
    days = []
    for lag in range(4):
        up = hh[:, lag:] / op[:, lag : lag + 1] >= 1.05 - 1e-12
        dn = ll[:, lag:] / op[:, lag : lag + 1] <= 0.95 + 1e-12
        u = np.where(up.any(1), up.argmax(1) + lag + 1, 11)
        v = np.where(dn.any(1), dn.argmax(1) + lag + 1, 11)
        out["order" + str(lag)] = np.select(
            [u < v, u > v, u == 11], [0, 1, 3], default=2
        )
        out["hit" + str(lag)] = u < 11
        out["loss" + str(lag)] = v < 11
        out["ret" + str(lag)] = forward("c")[:, -1] / op[:, lag] - 1
        win.append(u < v)
        days.append(u)
        if lag == 0:
            out.update(upDay=u, downDay=v)
    out["waitBetter"] = np.logical_or.reduce(
        [
            win[j]
            & (~win[0] | ((op[:, j] < op[:, 0]) & (days[0] > j) & (days[j] <= days[0])))
            for j in (1, 2, 3)
        ]
    )
    out["clean"] = out["hit0"] & ~out["loss0"]
    out["paidBoth"] = out["hit0"] & out["loss0"]
    return pd.DataFrame(out)


def build(days, assets, names):
    df, seq, norm, z, dist = make(days, assets, names)
    r = pd.DataFrame({s: np.log(a.c).diff() for s, a in assets.items()})
    fac = r[factor_names]
    assert np.isfinite(fac.iloc[1:].values).all()
    chunks = []
    sequences = []
    extra = []
    betas = []
    for s, g in df.groupby("sym", sort=False):
        a = assets[s]
        i = g.i.values
        b, _alpha, fit, ok = regress(r[s], fac, s)
        # Residual path at each session constructed using only past exposures.
        residual = (r[s] - fit).where(ok)
        st = residual.rolling(20, min_periods=10).std().shift().clip(lower=0.001)
        normres = (residual / st).clip(-8, 8)
        excess = residual.rolling(5).sum()
        rel = np.log(a.c / a.o)
        features = pd.DataFrame(
            {
                "residual": residual * 25,
                "expected": fit * 25,
                "shock": normres,
                "firm5": excess * 10,
                "relative": rel / a.c.pct_change(fill_method=None).rolling(20).std(),
                "missing": (residual.isna()).astype(float),
            }
        )
        # Compare volatility and movement to the same stock's trailing history.
        vol = r[s].rolling(20).std()
        residvol = residual.rolling(20, min_periods=10).std()
        ctx = pd.DataFrame(b, columns=["beta" + k for k in factor_names])
        for k, series in {
            "sigma": vol,
            "residSigma": residvol,
            "r5": r[s].rolling(5).sum(),
            "shock5": excess,
            "volume": np.log(a.v),
        }.items():
            hist = series.shift().rolling(252, min_periods=20)
            ctx[k + "Z"] = ((series - hist.mean()) / hist.std().clip(0.00001)).values
        ctx["sigma"] = vol.values * 25
        ctx["resSigma"] = residvol.values * 25
        ctx["betaValid"] = ok.astype(float)
        obs = events(a, i)
        # Excess return target: frozen pre-signal beta vs synchronized ETF open-to-close moves.
        start = np.minimum(i + 1, len(days) - 1)
        end = np.minimum(i + 10, len(days) - 1)
        forward = np.stack(
            [
                np.log(assets[k].c.values[end] / assets[k].o.values[start])
                for k in factor_names
            ],
            axis=1,
        )
        obs["excess"] = np.log1p(obs.ret0) - (b[i] * forward).sum(1)
        obs["excessUp"] = obs.excess > 0
        obs.loc[g.y.values < 0, "excess"] = np.nan
        past = pd.DataFrame(index=np.arange(len(days)))
        for key, arr in [
            ("hit", obs.hit0),
            ("risk", obs.loss0),
            ("upfirst", obs.order0 == 0),
            ("early", obs.waitBetter),
        ]:
            past.loc[i, key] = np.where(g.y.values >= 0, arr.astype(float), np.nan)
        # No prior response less than 11 sessions old can enter history.
        lag = past.shift(11).rolling(252, min_periods=20)
        for key in past.columns:
            ctx["past" + key] = lag.mean()[key] - 0.5
        ctx["depth"] = lag.count()["hit"] / 252
        ctx["yesterdayRisk"] = np.log((a.c / a.c.shift()).abs()).abs().values * 25
        seqidx = i[:, None] + np.arange(-60, 1)
        sequences.append(features.to_numpy()[seqidx])
        extra.append(ctx.values[i])
        betas.append(ctx.iloc[i].reset_index(drop=True))
        chunks.append(obs)
    obs = pd.concat(chunks, ignore_index=True)
    meta = pd.concat(betas, ignore_index=True)
    tags = pd.concat([df, obs, meta], axis=1)
    assert tags.sym.tolist() == df.sym.tolist()
    assert np.all(
        tags.loc[tags.y >= 0, "hit0"]
        == (tags.loc[tags.y >= 0, "peak10"] >= 0.05 - 1e-12)
    )
    assert np.allclose(tags.loc[tags.y >= 0, "ret0"], tags.loc[tags.y >= 0, "finish"])

    def clean(x):
        return np.nan_to_num(x).clip(-8, 8).astype("f")

    rs = clean(np.concatenate(sequences))
    ex = clean(np.concatenate(extra))
    return tags, [seq, norm, z, dist, rs, ex]


def data(days, assets, names):
    df, arrays = build(days, assets, names)
    target = [
        df[["order" + str(i) for i in range(4)]].values.astype("int64"),
        df.y.values,
        df[["loss0", "clean", "waitBetter", "excessUp"]].values.astype("f"),
    ]
    return df, [torch.from_numpy(np.ascontiguousarray(x)) for x in arrays + target]
