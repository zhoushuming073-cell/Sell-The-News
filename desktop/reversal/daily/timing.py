"""Causal features, executable targets and separate buy / sell research scores."""

import numpy as np
import pandas as pd

PERIODS = (1, 3, 5, 10)
TARGETS = ("stabilize", "reverse", "entry", "exit", "risk")
WINDOWS = PERIODS + (3, 5, 5, 5, 5)
CLASSES = (3, 3, 3, 3, 2, 2, 2, 2, 2)


def structure(f):
    # A broken floor must not be silently replaced by today's new low.
    anchors = []
    level = None
    expiry = -1
    broken = False
    streak = 0
    prev = None
    for i, r in enumerate(f.itertuples()):
        if not np.isfinite(r.close):
            anchors.append((np.nan, 0, 0, 0, 0))
            level = prev = None
            streak = 0
            continue
        streak = streak + 1 if prev is not None and r.close > prev else 0
        prev = r.close
        if level is None or i > expiry:
            level = r.support
            expiry = i
            broken = False
            if r.low <= level + 0.25 * r.atr and r.close <= level + 1.5 * r.atr:
                expiry = i + 5
        was = broken
        if r.close < level - 0.1 * r.atr:
            broken = True
        if broken and r.close >= level + 0.1 * r.atr:
            broken = False
        contact = (
            r.low <= level + 0.25 * r.atr
            and r.high >= level - 0.25 * r.atr
            and r.close <= level + 1.5 * r.atr
        )
        anchors.append(
            (
                level,
                int(contact and not broken),
                int(broken),
                int(was and not broken),
                streak,
            )
        )
    return pd.DataFrame(
        anchors,
        index=f.index,
        columns=["anchor", "touch", "broken", "reclaim", "streak"],
    )


def inputs(f, x):
    a = structure(f)
    extra = pd.DataFrame(
        dict(
            distance=(f.close - a.anchor) / f.atr,
            touch=a.touch,
            broken=a.broken,
            reclaim=a.reclaim,
            streak=a.streak,
            maSlope=(f.ma5 - f.ma5.shift(2)) / f.atr,
            pullback=(f.high.rolling(5).max() - f.close) / f.atr,
            bounce=(f.close - f.low.rolling(5).min()) / f.atr,
            trend=(f.ma5 - f.ma20) / f.atr,
            buyFlow=f.pressure / 100,
            confirm=(f.state == "止跌确认").astype(float),
            turn=(f.state == "局部反转").astype(float),
        ),
        index=f.index,
    ).clip(-8, 8)
    # Disjoint trailing summaries; no centered windows or backward fill.
    history = [x] + [
        x.shift(offset).rolling(n).mean()
        for offset, n in [(1, 2), (3, 4), (7, 9), (16, 16)]
    ]
    features = pd.concat(history + [extra], axis=1).to_numpy(dtype="f")
    return features, a


def targets(f):
    entry = f.open.shift(-1)
    atr = f.atr
    labels = []
    for h in PERIODS:
        ret = (f.close.shift(-h) - entry) / atr
        margin = np.sqrt(h / 5)
        complete = f.close.rolling(h).count().shift(-h).eq(h) & ret.notna()
        labels.append(
            np.where(complete, np.select([ret > margin, ret < -margin], [0, 1], 2), -1)
        )
    safe = []
    for h in (3, 5):
        lo = f.low.rolling(h).min().shift(-h)
        safe.append(lo >= f.riskLine)
    labels.append(
        np.where(labels[1] >= 0, safe[0] & (f.close.shift(-3) >= f.close), -1)
    )
    labels.append(
        np.where(
            labels[2] >= 0,
            safe[1] & (f.close.shift(-5) > np.maximum(f.ma5, f.close + 0.75 * atr)),
            -1,
        )
    )
    # First passage after the next open. If a bar touches both limits and
    # the open resolves neither, exclude this head only.
    for sign in (1, -1):
        result = np.full(len(f), -2)
        for h in range(1, 6):
            start = sign * (f.open.shift(-h) - entry) / atr
            high = sign * ((f.high if sign > 0 else f.low).shift(-h) - entry) / atr
            low = sign * ((f.low if sign > 0 else f.high).shift(-h) - entry) / atr
            hit = np.select(
                [
                    start >= 1,
                    start <= -0.75,
                    (high >= 1) & (low <= -0.75),
                    high >= 1,
                    low <= -0.75,
                ],
                [1, 0, -1, 1, 0],
                -2,
            )
            result = np.where(result == -2, hit, result)
        labels.append(np.where(labels[2] >= 0, np.where(result == -2, 0, result), -1))
    labels.append(np.where(labels[2] >= 0, ~safe[1], -1))
    return np.stack(labels, axis=1).astype("i")


def score(row, anchor, probs):
    # Absolute, independent pressure scales. Scores are not return probabilities.
    state = row["state"]
    streak = int(anchor["streak"])
    breach = bool(anchor["broken"] or state == "破位")
    touch = bool(anchor["touch"] and not breach)
    recovering = state in ("止跌确认", "局部反转", "阶段反弹")
    rising = row["channel"] == "上行通道"
    weak = (
        state in ("下跌", "低位整理") or row["channel"] == "下行通道"
    ) and not recovering
    hot = "不追涨" in row["guard"]
    changes = []

    def add(reason, buy, sell):
        b, s = round(buy), round(sell)
        if b or s:
            changes.append([reason, b, s])

    add(
        "下行通道" if row["channel"] == "下行通道" else "上行通道",
        6 if rising else -7 if row["channel"] == "下行通道" else 0,
        -4 if rising else 7 if row["channel"] == "下行通道" else 0,
    )
    if weak:
        add("调整未确认结束", -15, 10)
    if state == "局部反转":
        add("局部反转", 22, -14)
    if state == "止跌确认":
        add("止跌确认", 17, -10)
    if state == "阶段反弹":
        add("反弹待确认", 5, 3)
    if touch:
        add(
            "触及支撑" if row["close"] < anchor["anchor"] else "回踩守住",
            8 if row["close"] < anchor["anchor"] else 15,
            -5,
        )
    if anchor["reclaim"] and not breach:
        add("收复原支撑", 9, -7)
    if breach:
        add("支撑失效", -35, 35)
    if (
        row["high"] >= row["resist"] - 0.15 * row["atr"]
        and row["close"] < row["resist"]
    ):
        add("上方承压", -8, 12)
    add("量价强弱", (row["pressure"] - 50) * 0.1, (50 - row["pressure"]) * 0.08)
    if probs is not None:
        stop, turn, entry, exit_, risk = probs[12:17]
        tilt = sum(
            (probs[j * 3] - probs[j * 3 + 1]) * w
            for j, w in enumerate((0.15, 0.3, 0.35, 0.2))
        )
        add("多周期方向", tilt * 22, -tilt * 20)
        add(
            "入场与回撤",
            (entry - 0.38) * 32 - (risk - 0.37) * 18,
            (exit_ - 0.38) * 32 + (risk - 0.37) * 20,
        )
        if weak or recovering or touch:
            add(
                "止跌与反转",
                (stop - 0.35) * 15 + (turn - 0.20) * 15,
                (0.35 - stop) * 10 + (0.2 - turn) * 10,
            )
    if streak >= 2:
        add(f"连涨 {streak} 日", -min(36, (streak - 1) * 7), min(28, (streak - 1) * 5))
    if hot:
        add("短线过热", -19, 17)
    buy = 42 + sum(x[1] for x in changes)
    sell = 37 + sum(x[2] for x in changes)
    if weak:
        buy = min(buy, 42 if touch else 27)
    if breach:
        buy = min(buy, 9)
        sell = max(sell, 79)
    if hot:
        buy = min(buy, 24)
    if streak >= 3:
        buy = min(buy, max(6, 32 - 7 * (streak - 3)))
    buy = max(0, min(100, buy))
    sell = max(0, min(100, sell))
    add(
        "风险上限与边界",
        buy - 42 - sum(x[1] for x in changes),
        sell - 37 - sum(x[2] for x in changes),
    )
    mode = (
        "破位警戒"
        if breach
        else "避免追高"
        if hot or streak >= 3
        else "收复支撑"
        if anchor["reclaim"]
        else "支撑观察"
        if touch
        else "调整未确认"
        if weak
        else row["guard"]
    )
    return dict(
        buy=buy,
        sell=sell,
        mode=mode,
        changes=changes,
        level=float(anchor["anchor"]),
        streak=streak,
    )
