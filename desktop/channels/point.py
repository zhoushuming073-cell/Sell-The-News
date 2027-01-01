"""Point-in-time price basis shared by rolling inference and chart replay.

Only events already effective and already known on the observation date can
modify past bars. Price corrections are applied to sessions before the ex-date;
the model's final close and channel levels are always in T's raw dollars.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict

import numpy as np

DDL = """
CREATE TABLE IF NOT EXISTS adjustments(symbol text,known text,ex text,price real,volume real,
    primary key(symbol,known,ex)) without rowid;
CREATE TABLE IF NOT EXISTS discontinuities(symbol text,known text,reason text,
    primary key(symbol,known)) without rowid;
"""


def returns(close, events):
    daily = np.divide(
        close[1:], close[:-1], out=np.ones(len(close) - 1), where=close[:-1] > 0
    )
    windows = np.lib.stride_tricks.sliding_window_view(daily, 126)
    if events:
        windows = windows.copy()
        for known, ex, p, v in events:
            # At T the oldest return in the window ends at T - 125.
            if ex < 1 or p == 1:
                continue
            t = np.arange(max(126, known, ex), min(len(close), ex + 126))
            if len(t):
                windows[t - 126, 125 + ex - t] /= p
    return windows - 1


def betas(prices, times, actions, stops):
    """OLS on the latest 126 available, contiguous returns at each T, incl. SPY events."""
    bench = prices["SPY"]
    count = len(times)
    if count < 127:
        return {s: (x, n, np.full(count, np.nan)) for s, (x, n) in prices.items()}
    market = returns(bench[0][:, 3], actions.get("SPY", []))
    market -= market.mean(axis=1, keepdims=True)
    var = np.einsum("ij,ij->i", market, market)
    valid = (bench[1][126:] >= 127) & (var > 1e-12)
    out = {}
    for s, (x, n) in prices.items():
        beta = np.full(count, np.nan)
        if np.max(n) >= 127:
            r = returns(x[:, 3], actions.get(s, []))
            cov = np.einsum("ij,ij->i", r, market)
            beta[126:] = np.where(
                valid & (n[126:] >= 127), cov / np.maximum(var, 1e-12), np.nan
            )
            for k in ("SPY", s):
                for start in stops.get(k, []):
                    beta[start : start + 126] = np.nan
        out[s] = (x, n, beta)
    return out


class Rolling:
    """Apply event deltas in sequence, retaining untouched quotes alongside the rolling view."""

    def __init__(self, days, prices, events):
        self.days = days
        self.pending = defaultdict(list)
        self.changed = {}
        self.clock = -1
        self.rows = []
        self.stops = []
        self.reset = {}
        self.halts = defaultdict(list)
        actions = defaultdict(list)
        blocked = defaultdict(list)

        def add(s, known, ex, pair):
            p, v = map(float, pair)
            if known < ex or not (
                np.isfinite(p) and np.isfinite(v) and p > 0 and v > 0
            ):
                raise ValueError(s + " 公司行动倍率无效")
            if s not in prices or known > days[-1] or ex < days[0]:
                return
            i = bisect_left(days, known)
            j = bisect_left(days, ex)
            self.rows.append((s, known, ex, p, v))
            if j == 0:
                return
            self.pending[i].append((s, j, p, v))
            actions[s].append((i, j, p, v))

        for s, regular in events.items():
            for d, pair in regular.items():
                add(s, d, d, pair)
        for s, late in events.late.items():
            for known, by_date in late.items():
                for ex, pair in by_date.items():
                    add(s, known, ex, pair)
        for s, issues in events.blocked.items():
            for d, reason in issues.items():
                if days[0] <= d <= days[-1] and s in prices:
                    i = bisect_left(days, d)
                    self.halts[i].append(s)
                    blocked[s].append(i)
                    self.stops.append((s, d, str(reason)))
        self.prices = betas(prices, days, actions, blocked)

    def advance(self, t):
        if t <= self.clock:
            raise ValueError("滚动窗口日期倒退")
        for i in range(self.clock + 1, t + 1):
            for s in self.halts.get(i, []):
                self.reset[s] = i
            for s, j, p, v in self.pending.get(i, []):
                if s not in self.changed:
                    self.changed[s] = self.prices[s][0].copy()
                x = self.changed[s]
                x[:j, :4] *= p
                x[:j, 4] *= v
        self.clock = t

    def store(self, db):
        db.executemany("insert into adjustments values(?,?,?,?,?)", self.rows)
        db.executemany("insert into discontinuities values(?,?,?)", self.stops)


def basis(bars, events, backward=True):
    """Display all candles in the signal day's units. No later action changes a pre-T candle."""
    for b in bars:
        p = v = 1.0
        for known, ex, pf, vf in events:
            if backward:
                if b["date"] < ex:
                    p *= pf
                    v *= vf
            elif b["date"] >= known:
                p /= pf
                v /= vf
        if p != 1:
            for field in ("open", "high", "low", "close"):
                b[field] *= p
        if v != 1:
            b["volume"] = int(round(b["volume"] * v))
    return bars
