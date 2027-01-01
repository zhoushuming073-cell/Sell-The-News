"""V1.9 lower-boundary timing. Prices must end on the signal date T.
No ticker, shape score, outcome, or T+1 prices are inputs.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ARTIFACT = HERE / "entry.json"


def _coordinates(bars: np.ndarray, lines: np.ndarray) -> np.ndarray:
    bars = np.asarray(bars, dtype=np.float64)
    lines = np.asarray(lines, dtype=np.float64)
    if bars.ndim != 3 or bars.shape[1:] != (40, 4) or lines.shape != (len(bars), 4):
        raise ValueError("Expected [N,40,4] daily OHLC, [N,4] V0 endpoints")
    if not np.all(np.isfinite(bars)) or not np.all(np.isfinite(lines)):
        raise ValueError("Non-finite chart input")
    if np.any(lines[:, 2:] <= lines[:, :2]):
        raise ValueError("V0 channel width must be positive at both ends")
    t = np.linspace(0.0, 1.0, 40)[None, :]
    floor = lines[:, 0, None] * (1 - t) + lines[:, 1, None] * t
    widths = lines[:, 2:] - lines[:, :2]
    width = widths[:, 0, None] * (1 - t) + widths[:, 1, None] * t
    return (bars - floor[:, :, None]) / width[:, :, None]


def features(bars: np.ndarray, lines: np.ndarray) -> dict[str, np.ndarray]:
    """Distances in units of the V0 channel's local height. No future data."""
    p = _coordinates(bars, lines)
    low, close = p[:, -1, 2:].T
    return {
        "close": close,
        "low": low,
        "low_above": np.maximum(low, 0),
        "prior_fall": np.maximum(p[:, -2, 3] - close, 0),
    }


def kernel(x, centers, scales):
    """Gaussian basis with one scale per coordinate, for both fit and inference."""
    x = np.asarray(x)
    centers = np.asarray(centers)
    d2 = np.zeros((len(x), len(centers)))
    for col, scale in enumerate(scales):
        diff = (x[:, col, None] - centers[None, :, col]) / scale
        d2 += diff * diff
    return np.exp(-0.5 * d2)


def support_weight(phi, artifact):
    """Taper extrapolation beyond observed T close/low ranges, not inside them."""
    support = artifact["support"]
    gap = np.zeros(len(phi["close"]))
    for name, (lo, hi) in support["ranges"].items():
        a = np.asarray(phi[name])
        gap = np.maximum(gap, np.maximum(lo - a, a - hi))
    return np.exp(-0.5 * (gap / support["typical_move"]) ** 2)


def _score(phi, artifact):
    x = np.column_stack([phi[k] for k in artifact["columns"]])
    if (
        artifact["method"] != "robust_gaussian_ridge"
        or artifact["version"] != "1.9-entry"
    ):
        raise ValueError("Wrong V1.9 entry model artifact")
    base = kernel(x, artifact["centers"], artifact["scales"]) @ np.asarray(
        artifact["alpha"]
    )
    return np.clip(base, 0, 100) * support_weight(phi, artifact)


@lru_cache(maxsize=1)
def _load(path, mtime_ns):
    return json.loads(path.read_text(encoding="utf-8"))


def predict(bars: np.ndarray, lines: np.ndarray) -> np.ndarray:
    """Return N timing preference scores from [N,40,OHLC] and [N,4] V0 lines.

    lines columns are lower_start, lower_end, upper_start, upper_end.
    Example: scores = predict(bars, lines)  # 0–100, not a probability
    """
    artifact = _load(ARTIFACT, ARTIFACT.stat().st_mtime_ns)
    return _score(features(bars, lines), artifact)
