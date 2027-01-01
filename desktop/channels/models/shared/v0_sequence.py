"""Numerical inference extracted from sealed V7 1.8. See tests/channels/extract.py."""

import numpy as np

WIDTH = 40


def _prices(bars):
    """Read exactly the original fitted window. Last row is the as-of day."""
    x = np.asarray(bars, dtype=float)
    if x.ndim == 2:
        x = x[None]
    if x.ndim != 3 or x.shape[2] not in (4, 5) or x.shape[1] < WIDTH or (not len(x)):
        raise ValueError(f"Expected [sample, >= {WIDTH} bars, OHLC(V)]")
    x = x[:, -WIDTH:, :4]
    if not (
        np.isfinite(x).all()
        and (x > 0).all()
        and np.all(x[:, :, 1] >= x[:, :, 2:].max(axis=2))
        and np.all(x[:, :, 2] <= x[:, :, 3])
    ):
        raise ValueError("Invalid OHLC window")
    return np.log(x)


def _frame(x):
    """Remove affine log drift and scale before learning signed corrections."""
    t = np.linspace(-1.0, 1.0, x.shape[1])
    p = x.mean(axis=2)
    mid = p.mean(axis=1, keepdims=True)
    tilt = np.sum((p - mid) * t, axis=1, keepdims=True) / np.sum(t * t)
    base = mid + tilt * t
    residual = x - base[:, :, None]
    scale = np.sqrt(np.mean(residual**2, axis=(1, 2)))
    scale = np.maximum(scale, np.finfo(float).eps ** 0.5)
    return (base[:, [0, -1]], scale, residual / scale[:, None, None])


def _excursions(y):
    """Phase-free lag profiles. Reversal equals min of the two opposing moves.

    For any lag l, if changes a and b have the same sign then
    |a| + |b| - |a+b| = 0. Opposite moves give twice the smaller excursion.
    Averaging these terms over all starting points rewards repeated motion.
    """
    n = y.shape[1]
    out = []
    for lag in range(1, (n - 1) // 2 + 1):
        change = y[:, lag:] - y[:, :-lag]
        magnitude = np.abs(change)
        a, b = (change[:, :-lag], change[:, lag:])
        back = 0.5 * (np.abs(a) + np.abs(b) - np.abs(a + b))
        mass = magnitude.mean(axis=1)
        rms = np.sqrt(np.mean(magnitude * magnitude, axis=1))
        distributed = mass / np.maximum(rms, np.finfo(float).eps)
        out.extend((mass, back.mean(axis=1), distributed))
    return np.stack(out, axis=1)


def _features(x):
    base, scale, residual = _frame(x)
    mean = residual.mean(axis=2)
    raw = (x.mean(axis=2) - base[:, :1]) / scale[:, None]
    leg = np.diff(raw, axis=1)
    energy = np.sum(leg * leg, axis=1)
    path_length = np.sum(np.abs(leg), axis=1)
    trend = (base[:, 1] - base[:, 0]) / scale
    ranges = residual[:, :, 1] - residual[:, :, 2]
    bodies = np.abs(residual[:, :, 0] - residual[:, :, 3])
    texture = np.column_stack(
        [
            np.abs(trend),
            np.abs(raw[:, -1] - raw[:, 0]) / np.maximum(path_length, 1e-12),
            np.max(leg * leg, axis=1) / np.maximum(energy, 1e-12),
            path_length,
            ranges.mean(axis=1),
            ranges.std(axis=1),
            bodies.mean(axis=1),
            np.std(bodies, axis=1),
            np.max(np.abs(mean), axis=1),
            np.mean(np.abs(mean), axis=1),
        ]
    )
    shape_blocks = [_excursions(mean), _excursions(raw), texture]
    return (base, scale, residual.reshape(len(x), -1), shape_blocks)


def _transform(blocks, params):
    if len(blocks) != len(params):
        raise ValueError("Feature groups do not match training")
    return np.concatenate(
        [(z - mu) / scale for z, (mu, scale) in zip(blocks, params)], axis=1
    )


def _distances(a, b):
    d2 = np.sum(a * a, axis=1)[:, None] + np.sum(b * b, axis=1)[None] - 2 * a @ b.T
    return np.maximum(d2, 0.0) / a.shape[1]


def _rail_predict(model, base, scale, seq):
    kernel = np.exp(-0.5 * _distances(seq, model["training"]) / model["length"])
    coords = model["origin"] + kernel @ model["alpha"]
    center = base + coords[:, :2] * scale[:, None]
    half = np.exp(coords[:, 2:]) * scale[:, None] / 2
    return np.exp(np.column_stack([center - half, center + half]))


def predict_many(bundle, bars):
    """Batched inference. Rows must already be right-truncated at their as-of day."""
    if bundle["width"] != WIDTH:
        raise ValueError("Model and runtime widths differ")
    x = _prices(bars)
    base, scale, seq, waves = _features(x)
    model = bundle["shape_model"]
    z = _transform(waves, model["norms"])
    response = model["model"].predict_proba(z)[:, 1]
    response[np.all(x == x[:, :1], axis=(1, 2))] = 0.0
    rail = _rail_predict(bundle["rail_model"], base, scale, seq)
    return {"rail": rail, "shape": response}
