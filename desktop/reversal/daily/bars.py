"""Daily observations. All features use information available at the close."""

import datetime as dt
import numpy as np
import pandas as pd
from data import NY

H = 5
W = 32
K = 60


def days_closed(m, now=None, at=None):
    now = now or dt.datetime.now(NY).replace(tzinfo=None)
    if at:
        dt.date.fromisoformat(at)
    latest = str(
        m.db.execute(
            "select max(trade_date) from read_parquet(?) where adjustment='raw' and feed='sip'",
            [m.files["raw"]],
        ).fetchone()[0]
    )
    days = [
        d
        for d in sorted(m.length)
        if d <= min(latest, at or latest)
        and dt.datetime.fromisoformat(d)
        + dt.timedelta(minutes=570 + int(m.length[d]) + 30)
        <= now
    ]
    if len(days) < K + W:
        raise ValueError("可用收盘历史过短")
    return days


def load(m, names, days):
    if not m.files["actions"]:
        raise ValueError("缺少公司行动记录")
    tab = m.query(
        """select symbol,trade_date::varchar d,open o,high h,low l,close c,volume v
        from read_parquet(?) where adjustment='raw' and feed='sip' and symbol in (select unnest(?))
        and trade_date between ?::date and ?::date order by symbol,d""",
        [m.parts("raw", days[0], days[-1]), names, days[0], days[-1]],
    )
    actions = {}
    for s, d, a, old, new in m.db.execute(
        """select symbol,coalesce(ex_date,effective_date)::varchar,action_type,old_rate,new_rate
        from read_parquet(?) where symbol in (select unnest(?)) and action_type not in ('cash_dividend','name_change')""",
        [m.files["actions"], names],
    ).fetchall():
        if d and days[0] <= d <= days[-1]:
            z = actions.setdefault(s, {})
            z[d] = z.get(d, 1) * (
                new / old
                if a in ("forward_split", "reverse_split")
                and new
                and old
                and min(old, new) > 0
                else 0
            )
    return {s: prepare(g, days, actions.get(s, {})) for s, g in tab.groupby("symbol")}


def prepare(g, days, actions):
    a = (
        g.loc[~g.d.duplicated(keep=False)]
        .set_index("d")[["o", "h", "l", "c", "v"]]
        .astype(float)
        .reindex(days)
    )
    ok = (
        np.isfinite(a).all(axis=1)
        & (a.v > 0)
        & (a.l > 0)
        & (a.l <= a[["o", "c"]].min(axis=1))
        & (a.h >= a[["o", "c"]].max(axis=1))
    )
    mult = pd.Series(actions, dtype=float).reindex(days, fill_value=1)
    f = mult.replace(0, 1).cumprod()
    a[["o", "h", "l", "c"]] = a[["o", "h", "l", "c"]].mul(f, axis=0)
    a.v /= f
    ok &= (mult > 0) & ~((a.o / a.c.shift()).apply(np.log).abs() > np.log(1.8))
    a.loc[~ok] = np.nan
    a["factor"] = f
    return a


def observe(a):
    # Each channel projects the prior 60 closes one step. Today's break cannot widen it.
    c, h, l, o, v = a.c, a.h, a.l, a.o, a.v
    prev = c.shift()
    atr = (
        (
            pd.concat([h, prev], axis=1).max(axis=1)
            - pd.concat([l, prev], axis=1).min(axis=1)
        )
        .rolling(14)
        .mean()
    )
    scale = atr.shift().clip(lower=prev * 0.0001)
    z = np.log(prev.to_numpy())
    X = np.lib.stride_tricks.sliding_window_view(z, K)
    t = np.arange(K) - (K - 1) / 2
    b = (X * t).sum(axis=1) / (t @ t)
    mean = X.mean(axis=1)
    fit = mean[:, None] + b[:, None] * t
    err = np.mean((X - fit) ** 2, axis=1)

    def col(x):
        return pd.Series(np.r_[np.full(K - 1, np.nan), x], index=c.index)

    slope = col(b)
    center = col(np.exp(mean + b * (K + 1) / 2))
    r2 = col(1 - err / np.maximum(X.var(axis=1), 1e-12))
    width = np.maximum(col(1.8 * np.sqrt(err)), 0.75 * scale / prev)
    upper = center * np.exp(width)
    lower = center * np.exp(-width)
    speed = slope * 20 * prev / scale
    ch = np.select(
        [(speed < -1.5) & (r2 >= 0.25), (speed > 1.5) & (r2 >= 0.25)],
        ["下行通道", "上行通道"],
        "震荡区间",
    )
    floor = l.shift().rolling(10).min()
    ceiling = h.shift().rolling(10).max()
    recent = l.rolling(5).min()
    ma = c.rolling(5).mean()
    mid = c.rolling(20).mean()
    rvol = v / v.shift().rolling(20).median()
    r3 = (c - c.shift(3)) / scale
    stretch = (c - mid) / scale
    breach = (c < floor - 0.1 * scale) | (c < lower - 0.25 * scale)
    # A swing low only becomes observable two bars later.
    low = (
        (l.shift(2) == l.shift(2).rolling(8).min())
        & (l.shift() > l.shift(2))
        & (l > l.shift(2))
        & (c > c.shift())
        & (c > ma)
    )
    weak = (c.shift(3) < c.shift(8)) | (ch == "下行通道") | (c.shift(3) < mid.shift(3))
    turn = (
        weak
        & (c > ceiling)
        & (c > mid)
        & (ma > ma.shift(2))
        & (l.rolling(3).min() > l.shift(3).rolling(5).min())
    )
    rally = (r3 > 0.5) & (c >= ma)
    falling = (r3 < -0.5) & (c < ma)
    stage = np.select(
        [
            breach,
            turn,
            low,
            rally & weak,
            rally,
            falling,
            (c < mid) & (r3.abs() <= 0.5),
        ],
        ["破位", "局部反转", "止跌确认", "阶段反弹", "短线上行", "下跌", "低位整理"],
        "震荡",
    )
    hot = (stretch > 2.5) | (r3 > 2.2) | (c > upper + 0.25 * scale)
    # Observed buying pressure is a heuristic, never a forecast.
    clv = (c - l) / (h - l).replace(0, np.nan)
    score = (
        20 * (c > o).astype(int)
        + 20 * (c > prev).astype(int)
        + 20 * (c > ma).astype(int)
        + 20 * (clv >= 0.7).astype(int)
        + 20 * ((rvol > 1.2) & (c > prev)).astype(int)
    )
    advice = np.select(
        [breach, hot, falling, turn, low, rally & weak],
        [
            "破位警戒",
            "偏离过大 · 不追涨",
            "调整中",
            "观察突破能否守住",
            "观察回踩",
            "反弹待确认",
        ],
        "等待方向",
    )
    f = pd.DataFrame(
        dict(
            close=c,
            open=o,
            high=h,
            low=l,
            volume=v,
            factor=a.factor,
            atr=scale,
            ma5=ma,
            ma20=mid,
            ma60=c.rolling(60).mean(),
            channel=ch,
            state=stage,
            guard=advice,
            pressure=score,
            lo=lower,
            hi=upper,
            center=center,
            slope=slope,
            r2=r2,
            support=floor,
            resist=ceiling,
            riskLine=recent - 0.25 * scale,
            three=c / c.shift(3) - 1,
            volRatio=rvol,
            stretch=stretch,
        ),
        index=c.index,
    )
    gap = ((c - f.riskLine) / scale).clip(0, 8)
    features = pd.DataFrame(
        dict(
            distance=gap,
            logDistance=np.log1p(gap),
            ret=(c - prev) / scale,
            gap=(o - prev) / scale,
            range=(h - l) / scale,
            location=clv.fillna(0.5),
            volume=np.log(rvol),
            speed=speed,
            fit=r2,
            position=(c - center) / scale,
            low=(c - floor) / scale,
            high=(c - ceiling) / scale,
            short=r3,
            stretch=stretch,
            volatility=scale / prev * 20,
            drawdown=(c / h.rolling(20).max() - 1) * 10,
        ),
        index=c.index,
    )
    valid = c.rolling(K + 1).count().eq(K + 1) & np.isfinite(features).all(axis=1)
    return f.where(valid), features.clip(-8, 8).where(valid)


def labels(f):
    # No labels unless all five sessions have closed and are valid.
    end = f.close.shift(-H)
    low = f.low.rolling(H).min().shift(-H)
    ret = (end - f.open.shift(-1)) / f.atr
    frame = pd.DataFrame(
        dict(
            direction=np.select([ret > 1, ret < -1], [0, 1], 2),
            risk=(low < f.riskLine).astype(int),
        ),
        index=f.index,
    )
    return frame.where(low.notna() & ret.notna())
