"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np

WIDTH = 40

from .v0_swings import _turns


def fraction(x, rails):
    a, b, c, d = rails.T
    lo = np.linspace(a, b, WIDTH, axis=1)
    hi = np.linspace(c, d, WIDTH, axis=1)
    return (np.exp(x) - lo[:, :, None]) / (hi - lo)[:, :, None]


def measures(frac):
    price = frac.mean(axis=2)
    low, high = (frac[:, :, 2], frac[:, :, 1])
    trend = np.linspace(-1, 1, WIDTH)
    depth, excursion, energy = _turns(np.clip(price, 0, 1))
    violation = np.maximum(-price, price - 1).clip(min=0)
    width = (high - low).mean(axis=1)
    travel = np.diff(price, axis=1)
    path = np.abs(travel).sum(axis=1)
    t = trend[None, :]
    w = np.maximum((high - low).mean(axis=1, keepdims=True), 1e-08)
    lower = np.exp(-np.maximum(np.maximum(low, -high), 0.0) / w)
    upper = np.exp(-np.maximum(np.maximum(1.0 - high, low - 1.0), 0.0) / w)

    def spread(a):
        wgt = a / np.maximum(a.sum(axis=1, keepdims=True), 1e-08)
        return np.sqrt(
            np.maximum(
                np.sum((t - np.sum(t * wgt, axis=1, keepdims=True)) ** 2 * wgt, axis=1),
                0.0,
            )
        )

    side_a, side_b = (spread(lower), spread(upper))
    visits = np.minimum(lower.mean(axis=1), upper.mean(axis=1))
    pair = np.stack(
        [
            (lower[:, :-j] * upper[:, j:] + upper[:, :-j] * lower[:, j:]).mean(axis=1)
            for j in range(1, WIDTH)
        ],
        axis=1,
    )
    traversal = np.column_stack(
        [
            depth,
            np.log1p(excursion),
            np.log1p(energy),
            width,
            np.log1p(path),
            np.abs(price.mean(axis=1) - 0.5),
            violation.mean(axis=1),
            np.max(violation, axis=1),
            np.abs((price - 0.5) @ trend),
            visits,
            np.minimum(side_a, side_b),
            abs(side_a - side_b),
            np.std(price, axis=1),
            np.median(abs(travel), axis=1),
            np.max(abs(travel), axis=1),
        ]
    )
    return (traversal, pair)
