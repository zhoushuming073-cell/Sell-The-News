"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np

from scipy.special import softmax

WIDTH = 40

from .v0_swings import _turns

GROUPS = ("实际涨跌", "多日往返", "上下两侧的约束", "跳变与单日噪声", "前后连贯性")

EPS = 1e-12


def candles(bars):
    b = np.asarray(bars, float)
    if b.ndim != 3 or b.shape[1] < WIDTH or b.shape[2] not in (4, 5) or (not len(b)):
        raise ValueError("Need at least 40 complete daily candles")
    x = b[:, -WIDTH:, :4]
    o, h, l, c = x.transpose(2, 0, 1)
    if not (
        np.isfinite(x).all()
        and (x > 0).all()
        and (l <= np.minimum(o, c)).all()
        and (h >= np.maximum(o, c)).all()
    ):
        raise ValueError("Invalid daily OHLC")
    return np.log(x)


def _dom(change):
    a = np.abs(change)
    total = np.maximum(a.sum(axis=1), EPS)
    return (a.max(axis=1) / total, np.square(a / total[:, None]).sum(axis=1))


def _path(y, unit):
    """How much motion cannot be explained by the strongest single move?"""
    span = np.ptp(y, axis=1)
    diff = np.diff(y, axis=1)
    length = np.sum(abs(diff), axis=1)
    power = np.sum(diff**2, axis=1)
    net = abs(y[:, 0] - y[:, -1])
    d, excess, energy = _turns(y)
    up = (y - np.minimum.accumulate(y, axis=1)).max(axis=1)
    down = (np.maximum.accumulate(y, axis=1) - y).max(axis=1)
    weaker = np.minimum(up, down)
    coherence = 1 - np.minimum(1, power / np.maximum(energy, EPS))
    return [
        net / (span + unit),
        net / (length + unit),
        span / (length + unit),
        np.log1p(weaker / unit),
        weaker / (span + unit),
        d / (span + unit),
        np.log1p(d / unit),
        coherence,
        excess / (energy + unit**2),
        np.log1p(np.maximum(energy - span**2, 0) / (span**2 + unit**2)),
        np.log1p(span / unit),
        np.log1p(length / unit),
    ]


def _reversals(price, residual, unit):
    """Continuous opposing movement at every supported lag.

    A return created only by subtracting a trend does not move actual price
    both ways. Keep its common part with real motion as a separate feature.
    """

    def opposing(z, lag):
        move = z[:, lag:] - z[:, :-lag]
        a, b = (move[:, :-lag], move[:, lag:])
        return np.maximum((abs(a) + abs(b) - abs(a + b)) / 2, 0)

    mean = []
    maximum = []
    spread = []
    for lag in range(1, (WIDTH - 1) // 2 + 1):
        a = opposing(price, lag)
        b = opposing(residual, lag)
        shared = np.minimum(a, b) / unit[:, None]
        mean.append(shared.mean(axis=1))
        maximum.append(shared.max(axis=1))
        spread.append(shared.std(axis=1))
    avg, high, dev = (np.stack(v, axis=1) for v in (mean, maximum, spread))
    return [
        np.log1p(avg.mean(axis=1)),
        np.log1p(avg.max(axis=1)),
        np.log1p(high.max(axis=1)),
        avg.mean(axis=1) / (high.mean(axis=1) + EPS),
        np.log1p(dev.mean(axis=1)),
        avg @ np.linspace(0, 1, avg.shape[1]) / (avg.sum(axis=1) + EPS),
    ]


def _edges(l, h, mid, unit, t):
    a = softmax(-l / unit[:, None], axis=1)
    b = softmax(h / unit[:, None], axis=1)

    def width(p):
        return np.sqrt(np.maximum(0, p @ (t * t) - (p @ t) ** 2))

    def across(p, q):
        left = np.cumsum(p, axis=1) - p
        right = np.maximum(1 - np.cumsum(p, axis=1), 0)
        return (left * q * right).sum(axis=1)

    def anchor(p):
        s = mid - (mid * p).sum(axis=1)[:, None]
        return np.sqrt((p * s * s).sum(axis=1)) / unit

    def occupation(p):
        return 1 / np.sum(p**2, axis=1)

    out = []
    for u, v in (
        (width(a), width(b)),
        (across(a, b), across(b, a)),
        (occupation(a), occupation(b)),
        (anchor(a), anchor(b)),
    ):
        out.extend((np.minimum(u, v), np.maximum(u, v)))
    conflict = np.minimum(a, b).sum(axis=1)
    cross = np.abs(np.cumsum(a - b, axis=1)).mean(axis=1)
    out.extend(
        (
            abs((a - b) @ t),
            conflict,
            cross,
            np.log1p(np.maximum(0, ((b - a) * mid).sum(axis=1) / unit)),
        )
    )
    return out


def _segments(y, unit, t):
    n = y.shape[1]
    d = y - y.mean(axis=1, keepdims=True)
    j = np.arange(1, n)
    scale = np.std(y, axis=1) + unit
    w = np.sqrt(j / n * (1 - j / n))
    shift = abs(np.cumsum(d, axis=1)[:, :-1]) / (scale[:, None] * n * w)
    prev = np.maximum.accumulate(y, axis=1) - np.minimum.accumulate(y, axis=1)
    nxt = (
        np.maximum.accumulate(y[:, ::-1], axis=1)
        - np.minimum.accumulate(y[:, ::-1], axis=1)
    )[:, ::-1]
    imbalance = abs(prev[:, :-1] - nxt[:, 1:]) * w / scale[:, None]
    dy = np.abs(np.diff(y, axis=1))
    sub = np.cumsum(dy, axis=1) / (dy.sum(axis=1, keepdims=True) + EPS)
    return [
        shift.mean(axis=1),
        shift.max(axis=1),
        imbalance.mean(axis=1),
        imbalance.max(axis=1),
        np.max(abs(sub - j / (n - 1)), axis=1),
        np.abs(d @ (t * t)) / (scale * n),
    ]


def features(bars):
    """Price-scale and vertical-reflection invariant blocks."""
    x = candles(bars)
    o, h, l, c = x.transpose(2, 0, 1)
    p = x.mean(axis=2)
    t = np.linspace(-0.5, 0.5, WIDTH)
    d = p - p.mean(axis=1, keepdims=True)
    drift = d @ t / (t @ t)
    trend = drift[:, None] * t
    residual = d - trend
    tr = np.maximum(h[:, 1:], c[:, :-1]) - np.minimum(l[:, 1:], c[:, :-1])
    scale = np.maximum(tr.mean(axis=1), EPS)
    amp = np.ptp(p, axis=1)
    width = np.ptp(residual, axis=1)
    gap = np.abs(o[:, 1:] - c[:, :-1])
    body = np.abs(c - o)
    step = np.abs(np.diff(p, axis=1))
    raw = _path(p, scale) + [
        abs(drift) / (abs(drift) + width + scale),
        abs(drift) / (amp + scale),
    ]
    wave = _path(residual, scale) + _reversals(p, residual, scale)
    sides = _edges(l - trend, h - trend, residual, scale, t)
    jumps = [
        np.median(tr, axis=1) / scale,
        tr.std(axis=1) / scale,
        (h - l).mean(axis=1) / scale,
        body.mean(axis=1) / scale,
        gap.mean(axis=1) / scale,
        gap.max(axis=1) / (amp + scale),
        step.max(axis=1) / (amp + scale),
        step.max(axis=1) / (width + scale),
    ]
    for a in (gap, body, step, tr):
        jumps.extend(_dom(a))
    stability = _segments(residual, scale, t) + _segments(d, scale, t)
    parts = [np.column_stack(z) for z in (raw, wave, sides, jumps, stability)]
    cols = np.concatenate(parts, axis=1)
    move = np.diff(p, axis=1)
    valid = (move.max(axis=1) > 0) & (move.min(axis=1) < 0)
    if not np.isfinite(cols).all():
        raise ValueError("Non-finite shape features")
    return (cols, tuple((p.shape[1] for p in parts)), valid)


def likelihood(engines, cols):
    """Uncalibrated classifier support, never a success probability."""
    from scipy.special import expit

    return np.mean(
        [
            model.predict_proba(cols)[:, 1]
            if hasattr(model, "predict_proba")
            else expit(model.decision_function(cols))
            for model in engines
        ],
        axis=0,
    )
