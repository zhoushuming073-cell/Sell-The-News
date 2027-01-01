"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np


def _variation(y):
    """Quadratic variation maximized over partitions of *any* length.

    Squared distances favor meaningful excursions over tiny zigzags.
    A monotone path has zero excess over its endpoint displacement.
    """
    v = np.empty_like(y, dtype=float)
    v[:, 0] = 0.0
    for j in range(1, y.shape[1]):
        v[:, j] = (v[:, :j] + (y[:, j, None] - y[:, :j]) ** 2).max(axis=1)
    return v[:, -1]


def _turns(y):
    """Continuous traversal depth in both directions, with no touch count."""

    def retrace(z):
        before = np.minimum.accumulate(z, axis=1)
        after = np.minimum.accumulate(z[:, ::-1], axis=1)[:, ::-1]
        return (z - np.maximum(before, after)).max(axis=1)

    v = _variation(y)
    return (
        np.minimum(retrace(y), retrace(-y)),
        np.maximum(0.0, v - (y[:, -1] - y[:, 0]) ** 2),
        v,
    )
