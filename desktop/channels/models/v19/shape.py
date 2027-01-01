"""Independent V1.9 visual channel-shape score, on frozen V0 geometry only.

No market, date, ticker, entry target, candle after the signal, or model vote is
queried. The model is fitted by scoring19.shape.train, never at prediction time.
Both axes use common price coordinates. Positive rescaling and price offsets do
not affect the features, allowing the same logic on a schematic plot.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np

VERSION = "shape-v1.9-v0-40-v1"
MODEL_PATH = Path(__file__).with_name("shape.joblib")


def _check(bars, lines):
    x = np.asarray(bars, dtype=np.float64)
    l = np.asarray(lines, dtype=np.float64)
    if x.ndim != 3 or x.shape[1:] != (40, 4) or l.shape != (len(x), 4):
        raise ValueError(
            "shape requires OHLC[N,40,4], lines[N,4] = lower_start,lower_end,upper_start,upper_end"
        )
    bad = ~(
        np.isfinite(x).all(axis=(1, 2))
        & np.isfinite(l).all(axis=1)
        & (l[:, 2] > l[:, 0])
        & (l[:, 3] > l[:, 1])
    )
    # Permit rounding at quoted precision. Reject missing/reversed daily ranges.
    bad |= (x[:, :, 1] < x[:, :, 2]).any(axis=1)
    if bad.any():
        raise ValueError(
            f"shape requires finite, positive width V0 channels and valid ranges: rows {np.flatnonzero(bad)[:10].tolist()}"
        )
    return x, l


def _smooth(x):
    # Centered historical averages evaluated inside a completed 40-session panel.
    # No time step outside that panel is used.
    return (x[:, :-2] + x[:, 1:-1] + x[:, 2:]) / 3


def _travel(x):
    """Upward and downward travel without requiring a turn count or cutoff."""
    rise = x - np.minimum.accumulate(x, axis=1)
    fall = np.maximum.accumulate(x, axis=1) - x
    return rise.max(axis=1), fall.max(axis=1)


def _turn(x):
    """Depth/height of a turn supported by prices on both sides of the point."""
    left = np.maximum.accumulate(x, axis=1)
    right = np.maximum.accumulate(x[:, ::-1], axis=1)[:, ::-1]
    return np.minimum(left, right) - x


def _bounded_div(x, y):
    return x / np.maximum(1.0e-9, y)


def _extract(x, l):
    # Projection into a linear, not log-price, V0 channel.
    time = np.linspace(0.0, 1.0, 40)[None, :]
    lo = l[:, 0:1] + (l[:, 1:2] - l[:, 0:1]) * time
    hi = l[:, 2:3] + (l[:, 3:4] - l[:, 2:3]) * time
    width = hi - lo
    meanw = width.mean(axis=1)
    o, h, low, c = x.transpose(2, 0, 1)
    body = (o + h + low + 2 * c) / 5
    z = (body - lo) / width
    raw = (body - body[:, :1]) / meanw[:, None]
    rawclose = (c - c[:, :1]) / meanw[:, None]
    day = np.median((h - low) / width, axis=1)
    d = np.diff(rawclose, axis=1)
    ad = np.abs(d)
    gap = np.abs(o[:, 1:] - c[:, :-1]) / meanw[:, None]
    tr = (np.maximum(h[:, 1:], c[:, :-1]) - np.minimum(low[:, 1:], c[:, :-1])) / meanw[
        :, None
    ]
    excursion = np.maximum((lo - low) / width, 0.0) + np.maximum((h - hi) / width, 0.0)
    feats = {
        # Shape relative to its own noise. No raw price scale is exposed.
        "width:day_spread": day,
        "width:day_range_mean": np.mean((h - low) / width, axis=1),
        "width:true_range": np.median(tr, axis=1),
        "width:body": np.median(np.abs(c - o) / width, axis=1),
        # V0 fits parallel rails. A width-change feature would only encode
        # roundoff, amplified by standardization, so it is intentionally omitted.
        "width:tilt": np.abs((l[:, 1] - l[:, 0]) + (l[:, 3] - l[:, 2])) * 0.5 / meanw,
        "continuity:jump_share": _bounded_div(ad.max(axis=1), ad.sum(axis=1)),
        "continuity:gap_fraction": _bounded_div(gap.sum(axis=1), tr.sum(axis=1)),
        "continuity:gap_peak": gap.max(axis=1),
        "continuity:drift": _bounded_div(np.abs(rawclose[:, -1]), ad.sum(axis=1)),
        "continuity:burst": _bounded_div(np.linalg.norm(ad, axis=1), ad.sum(axis=1)),
        "edges:overrun": excursion.mean(axis=1),
        "edges:deep_overrun": excursion.max(axis=1),
        "edges:center_imbalance": np.abs(z.mean(axis=1) - 0.5),
    }
    # A broad wave should be visible at several scales, not just in one candle.
    for lag in (3, 7):
        move = np.abs(raw[:, lag:] - raw[:, :-lag]).mean(axis=1)
        feats[f"continuity:travel_{lag}"] = _bounded_div(move, ad.mean(axis=1))
    # Window and recent half. The second window lets a fading or developing
    # swing differ from an old one without a minimum number of crossings.
    for start, prefix in ((0, "overall"), (20, "recent")):
        p, rel = raw[:, start:], z[:, start:]
        smooth, srel = _smooth(p), _smooth(rel)
        rise, fall = _travel(smooth)
        back = np.minimum(rise, fall)
        turn = np.minimum(_turn(rel).max(axis=1), _turn(-rel).max(axis=1))
        localday = np.median((h[:, start:] - low[:, start:]) / width[:, start:], axis=1)
        # Each reaction is weighted continuously by proximity to the corresponding
        # rail, using the panel's observed daily spread for its distance unit.
        floor = _turn(rel) * _bounded_div(
            localday[:, None], localday[:, None] + np.abs(rel)
        )
        roof = _turn(-rel) * _bounded_div(
            localday[:, None], localday[:, None] + np.abs(rel - 1.0)
        )
        contact = np.minimum(floor.max(axis=1), roof.max(axis=1))
        changes = np.abs(np.diff(p, axis=1))
        r, f = _travel(rawclose[:, start:])
        vals = {
            "opposing_move": np.minimum(r, f),
            "smoothed_opposition": back,
            "opposition_days": _bounded_div(back, localday),
            "channel_range": np.ptp(srel, axis=1),
            "oscillation": np.std(srel, axis=1),
            "path": np.abs(np.diff(srel, axis=1)).sum(axis=1),
            "balance": _bounded_div(back, np.maximum(rise, fall)),
            "smoothed_share": _bounded_div(
                np.abs(np.diff(smooth, axis=1)).sum(axis=1), changes.sum(axis=1)
            ),
            "turn": turn,
            "rail_response": contact,
            "rail_depth": np.sqrt(np.mean(floor, axis=1) * np.mean(roof, axis=1)),
        }
        feats.update({prefix + ":" + k: v for k, v in vals.items()})
    return np.column_stack(list(feats.values())), tuple(feats)


def features(bars, lines):
    x, l = _check(bars, lines)
    if not len(x):
        return _extract(x, l)
    arrays = []
    for i in range(0, len(x), 1024):
        f, columns = _extract(x[i : i + 1024], l[i : i + 1024])
        arrays.append(f)
    out = np.vstack(arrays)
    if not np.isfinite(out).all():
        raise ValueError("Nonfinite channel-shape features")
    return out, columns


def predict_features(bundle, x):
    if bundle["version"] != VERSION:
        raise ValueError("Model schema mismatch")
    if not len(x):
        return np.empty(0)
    # Prevent linear extrapolation of individual out-of-support features.
    clipped = np.clip(x, bundle["low"], bundle["high"])
    p = np.stack([bundle["fitted"][k].predict(clipped) for k in bundle["blend"]])
    return np.clip(p.mean(axis=0), 0.0, 100.0)


@lru_cache(maxsize=1)
def _load(path, timestamp):
    return joblib.load(path)


def predict(bars, lines):
    """Score a batch of 40-bar OHLC + V0 rail endpoint panels in [0, 100]."""
    x, names = features(bars, lines)
    if not len(x):
        return np.empty(0)
    obj = _load(MODEL_PATH, MODEL_PATH.stat().st_mtime_ns)
    if names != obj["names"]:
        raise ValueError("Model feature schema mismatch")
    return predict_features(obj, x)
