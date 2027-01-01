"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np

from . import channel_presence as cp

WIDTH = 40

SCHEMA = "support-v2"

GROUPS = cp.GROUPS + ("此前双边支撑", "跨日波段幅度", "双边之间的往返")

EPS = 1e-12


def pair(rails):
    q = np.asarray(rails, float)
    if q.ndim == 3 and q.shape[1:] == (2, WIDTH):
        lo, hi = (q[:, 0], q[:, 1])
    elif q.ndim == 2 and q.shape[1] == 4:
        lo = np.linspace(q[:, 0], q[:, 1], WIDTH, axis=1)
        hi = np.linspace(q[:, 2], q[:, 3], WIDTH, axis=1)
    else:
        raise ValueError("Expected two curves or two pairs of endpoints")
    if not np.isfinite(q).all() or not ((lo > 0) & (hi > lo)).all():
        raise ValueError("Invalid channel")
    return (lo, hi)


def _both(cols, a, b):
    cols.extend((np.minimum(a, b), np.maximum(a, b)))


def _reach(lo, hi, x):
    """Soft support over prior days. Never let today's candle support itself."""
    l = lo[:, :-1]
    h = hi[:, :-1]
    bars = x[:, :-1]
    unit = np.mean(bars[:, :, 1] - bars[:, :, 2], axis=1, keepdims=True)
    unit = np.maximum(unit, EPS)
    al = np.exp(-abs(bars[:, :, 2] - l) / unit)
    au = np.exp(-abs(bars[:, :, 1] - h) / unit)

    def summaries(weights):
        total = weights.sum(axis=1)
        p = weights / np.maximum(total[:, None], EPS)
        n = weights.shape[1]
        t = np.linspace(0, 1, n)
        spread = np.sqrt(np.maximum(0, p @ (t * t) - (p @ t) ** 2))
        mass = weights.mean(axis=1)
        occupied = mass * (1.0 - (p * p).sum(axis=1))
        return (
            mass,
            weights.max(axis=1),
            occupied,
            spread * mass,
            np.mean(np.minimum.accumulate((1 - weights)[:, ::-1], axis=1), axis=1),
        )

    cols = []
    for a, b in zip(summaries(al), summaries(au)):
        _both(cols, a, b)

    def ordered(a, b):
        left = np.cumsum(a, axis=1) - a
        right = np.maximum(a.sum(axis=1, keepdims=True) - left - a, 0)
        return (left * b * right).mean(axis=1) / a.shape[1] ** 2

    _both(cols, ordered(al, au), ordered(au, al))
    for a, b in (
        (np.maximum(l - bars[:, :, 2], 0), np.maximum(bars[:, :, 1] - h, 0)),
        (np.maximum(l - bars[:, :, 3], 0), np.maximum(bars[:, :, 3] - h, 0)),
    ):
        _both(cols, (a / unit).mean(axis=1), (b / unit).mean(axis=1))
        _both(cols, (a / unit).max(axis=1), (b / unit).max(axis=1))
    return (np.column_stack(cols), al, au)


def _legs(lo, hi, x, al, au):
    """Compare a multi-session excursion with its biggest one-day step.

    For every ordered pair i<j remove the largest same-direction step on
    that leg. A single gap followed by flat candles contributes no sustained
    motion. Historical leg evidence excludes the live candle.
    """
    bars = x[:, :-1]
    p = bars.mean(axis=2)
    width = hi[:, :-1] - lo[:, :-1]
    unit = np.mean(bars[:, :, 1] - bars[:, :, 2], axis=1)
    unit = np.maximum(unit, EPS)
    z = (p - lo[:, :-1]) / width
    move = np.diff(p, axis=1)
    scale = width.mean(axis=1)
    i, j = np.triu_indices(z.shape[1], 1)

    def side(sign, left, right):
        interval = sign * (p[:, j] - p[:, i])
        positive = np.maximum(sign * move, 0)
        largest = np.concatenate(
            [
                np.maximum.accumulate(positive[:, k:], axis=1)
                for k in range(positive.shape[1])
            ],
            axis=1,
        )
        leg = np.maximum(interval - largest, 0)
        progress = np.maximum(sign * (z[:, j] - z[:, i]), 0)
        both = np.minimum(progress, leg / scale[:, None])
        start = left[:, i] * both
        finish = start * right[:, j]
        return (
            (
                np.log1p(leg.max(axis=1) / unit),
                np.log1p(leg.mean(axis=1) / unit),
                both.max(axis=1),
                both.mean(axis=1),
                (leg**2).sum(axis=1)
                / (np.maximum(interval, 0) ** 2).sum(axis=1).clip(min=EPS),
            ),
            (
                start.max(axis=1),
                start.mean(axis=1),
                finish.max(axis=1),
                finish.mean(axis=1),
            ),
        )

    f = side(1, al, au)
    b = side(-1, au, al)
    blocks = []
    for two in zip(f, b):
        cols = []
        for a, c in zip(*two):
            _both(cols, a, c)
        blocks.append(np.column_stack(cols))
    gap_share = np.max(move**2, axis=1) / np.maximum(np.sum(move**2, axis=1), EPS)
    blocks[0] = np.column_stack([blocks[0], gap_share, np.log1p(scale / unit)])
    return blocks


def features(bars, rails):
    base, sizes, ok = cp.features(bars)
    lo, hi = pair(rails)
    raw = np.asarray(bars, float)[:, -WIDTH:, :4]
    if len(raw) != len(lo):
        raise ValueError("Misaligned candles and proposals")
    norm = raw.mean(axis=(1, 2))
    lo, hi = (lo / norm[:, None], hi / norm[:, None])
    x = raw / norm[:, None, None]
    contact, al, au = _reach(lo, hi, x)
    added = [contact, *_legs(lo, hi, x, al, au)]
    z = np.column_stack([base, *added])
    if not np.isfinite(z).all():
        raise ValueError("Nonfinite structure evidence")
    return (z, (*sizes, *(b.shape[1] for b in added)), ok)


def predict(model, bars, rails):
    z, sizes, valid = features(bars, rails)
    if (
        model["schema"] != SCHEMA
        or tuple(model["groups"]) != sizes
        or len(model["groups"]) != len(GROUPS)
    ):
        raise ValueError("Unknown structure model")
    value = cp.likelihood(model["models"], z)
    if not np.isfinite(value).all():
        raise ValueError("Invalid structure classification")
    return dict(
        present=valid & (value >= model["cutoff"]),
        support=value,
        valid=valid,
        features=z,
    )
