"""V1.8 directional entry from 40 fully observed bars. No future labels or trading logic."""

import numpy as np
import pandas as pd
from ..shared import channel_support

T = np.linspace(0.0, 1.0, 40)
DESIGN = np.column_stack([np.ones(40), T, np.sin(4 * np.pi * T), np.cos(4 * np.pi * T)])
PINV = np.linalg.pinv(DESIGN)


def predict(bars, directions, support, up, down):
    """Return every proposed lower-bound test, including rejected geometry."""
    x = bars[:, -40:]
    log = np.log(x[:, :, 3])
    y = log - log[:, :1]
    coef = y @ PINV.T
    trend = coef[:, [0]] + coef[:, [1]] * T
    residual = y - coef @ DESIGN.T
    fit = 1.0 - np.sum(residual**2, axis=1) / np.maximum(
        np.sum((y - y.mean(axis=1, keepdims=True)) ** 2, axis=1), 1e-12
    )
    amp = np.hypot(coef[:, 2], coef[:, 3])
    noise = np.sqrt((residual**2).mean(axis=1))
    share = amp / np.maximum(amp + noise, 1e-12)
    quality = np.maximum(fit, 0.0) * amp / np.maximum(amp + noise, 1e-12)
    residual = y - trend
    a, b = np.quantile(residual, [0.1, 0.9], axis=1)
    slope = coef[:, 1]
    midlog = log[:, 0] + coef[:, 0] + slope
    w = np.maximum(b - a, 1e-12)
    close_pos = (residual[:, -1] - a) / w
    wick_pos = (np.log(np.maximum(x[:, -1, 2], 1e-12)) - midlog - a) / w
    eligible = (
        (quality >= 0.35)
        & ((close_pos <= 0.3) | (wick_pos <= 0.2))
        & (abs(slope) > 0.35 * np.maximum(amp, 1e-9))
    )
    ix = np.flatnonzero(eligible)
    if not len(ix):
        return {}
    low, mid, high = (
        np.exp(midlog[ix] + a[ix]),
        np.exp(midlog[ix]),
        np.exp(midlog[ix] + b[ix]),
    )
    slope = slope[ix]
    direction = np.where(slope > 0, "up", "down")
    rails = np.column_stack([low, high])[:, :, None] * np.exp(
        slope[:, None, None] * np.linspace(-1, 0, 40)
    )
    paired = channel_support.predict(support, bars[ix], rails)
    ok = paired["present"] & (directions[ix] == direction)
    o, h, l, c, v = x[ix].transpose(2, 0, 1)
    lc = np.log(c)
    r = np.diff(lc, axis=1)
    smooth = (lc[:, 2:] + lc[:, 1:-1] + lc[:, :-2]) / 3
    tr = np.log(np.maximum(h[:, 1:], c[:, :-1]) / np.minimum(l[:, 1:], c[:, :-1]))
    atr = np.maximum(tr.mean(axis=1), 1e-12)
    width = np.log(high / low)
    recent = l[:, -10:]
    features = pd.DataFrame(
        {
            "low_pos": np.log(l[:, -1] / low) / width,
            "close_pos": np.log(c[:, -1] / low) / width,
            "pullback_from_high": np.log(h[:, -11:-1].max(axis=1) / c[:, -1]) / width,
            "change_5d": np.log(c[:, -1] / c[:, -6]) / width,
            "days_from_low": np.argmin(recent[:, ::-1], axis=1),
            "bounce_from_low": np.log(c[:, -1] / recent.min(axis=1)) / width,
            "drift_over_width": np.abs(slope) / width,
            "path_efficiency": np.abs(smooth[:, -1] - smooth[:, 0])
            / np.maximum(np.abs(np.diff(smooth, axis=1)).sum(axis=1), 1e-12),
            "event_concentration": (r * r).max(axis=1)
            / np.maximum((r * r).sum(axis=1), 1e-12),
            "width_over_atr": width / atr,
            "oscillation_share": share[ix],
            "centre_atr": np.log(mid / c[:, -1]) / atr,
            "drift_atr": 10 * slope / 39 / atr,
            "ret_1_atr": r[:, -1] / atr,
            "close_in_day": (c[:, -1] - l[:, -1])
            / np.maximum(h[:, -1] - l[:, -1], 1e-12),
            "vol_ratio": v[:, -1] / np.maximum(np.median(v[:, :-1], axis=1), 1.0),
            "prior_under": (
                c[:, -5:]
                < low[:, None] * np.exp(slope[:, None] * np.arange(-4, 1) / 39)
            ).sum(axis=1),
            "quality": quality[ix],
            "is_down": (direction == "down").astype(int),
        }
    )
    results = {}
    for side, model in [("up", up), ("down", down)]:
        ids = np.flatnonzero(direction == side)
        if not len(ids):
            continue
        mat = features.loc[ids, model["features"]]
        scores = model["quality"].predict_proba(mat)[:, 1]
        hits = model["hit"].predict_proba(mat)[:, 1]
        probs = model["structure"].predict_proba(mat)
        classes = list(model["structure"].classes_)
        for i, score, hit, states in zip(ids, scores, hits, probs):
            results[int(ix[i])] = dict(
                v18_side=side,
                v18_quality=float(score),
                v18_pass=int(ok[i]),
                v18_signal=int(ok[i] and score >= 0.5),
                v18_lo=float(low[i]),
                v18_hi=float(high[i]),
                v18_mid=float(mid[i]),
                v18_slope=float(slope[i]),
                v18_hit=float(hit),
                v18_brief=float(states[classes.index("brief")]),
                v18_failed=float(states[classes.index("failed")]),
            )
    return results
