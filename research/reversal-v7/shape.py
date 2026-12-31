"""Point-in-time price-structure detector for Reversal V7.

The detector deliberately allows abstention.  It estimates whether the *past
window* contains repeatable two-sided repair around a drifting centre line.  It
never uses bars after the supplied window.  The heuristic probability is a
structural score until ``ChannelDetector.fit`` has been given independently
labelled examples.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass

import numpy as np
from scipy.special import expit

STATES = (
    "sideways_channel",
    "up_channel",
    "down_channel",
    "one_way_up",
    "one_way_down",
    "random",
    "forming",
    "decaying",
    "broken",
    "insufficient",
)


@dataclass(frozen=True)
class ChannelConfig:
    window: int = 60
    min_observations: int = 40
    min_touches_each_side: int = 2
    # A wide value avoids accidentally labelling a very volatile path a rail.
    max_width_over_vol: float = 8.0
    min_valid_probability: float = 0.55


@dataclass(frozen=True)
class ShapeResult:
    state: str
    effective_channel_probability: float
    channel_failure_probability: float
    confidence: float
    can_trade_channel: bool
    upper: float | None
    lower: float | None
    centre: float | None
    slope_per_bar: float | None
    width_log: float | None
    upper_touches: int
    lower_touches: int
    alternating_touch_rate: float
    repair_rate: float
    features: dict[str, float]

    def to_dict(self) -> dict:
        return asdict(self)


def _finite_series(close: Iterable[float]) -> np.ndarray:
    x = np.asarray(close, dtype=float).reshape(-1)
    if x.size == 0:
        return x
    good = np.isfinite(x) & (x > 0)
    return x[good]


def _theil_sen_slope(y: np.ndarray) -> float:
    n = len(y)
    if n < 2:
        return 0.0
    i, j = np.triu_indices(n, 1)
    slopes = (y[j] - y[i]) / (j - i)
    if slopes.size > 12_000:
        # Deterministic thinning keeps online latency bounded for long windows.
        pick = np.linspace(0, slopes.size - 1, 12_000, dtype=int)
        slopes = slopes[pick]
    return float(np.median(slopes))


def _touch_statistics(
    residual: np.ndarray, q10: float, q90: float
) -> tuple[int, int, float]:
    width = max(q90 - q10, 1e-9)
    # A point has to be close to a boundary before being counted as a touch.
    upper = residual >= q90 - 0.16 * width
    lower = residual <= q10 + 0.16 * width
    upper_count, lower_count = int(upper.sum()), int(lower.sum())
    side = np.where(upper, 1, np.where(lower, -1, 0))
    side = side[side != 0]
    if len(side) < 2:
        alternate = 0.0
    else:
        alternate = float(np.mean(side[1:] != side[:-1]))
    return upper_count, lower_count, alternate


def _repair_rate(residual: np.ndarray, q10: float, q90: float) -> float:
    """Historical boundary repair, using only observations already supplied."""
    width = max(q90 - q10, 1e-9)
    lower = np.flatnonzero(residual <= q10 + 0.16 * width)
    upper = np.flatnonzero(residual >= q90 - 0.16 * width)
    outcomes = []
    horizon = max(3, min(10, len(residual) // 5))
    for idx in lower:
        if idx + 1 < len(residual):
            outcomes.append(
                float(
                    np.max(residual[idx + 1 : min(len(residual), idx + horizon + 1)])
                    > q10 + 0.35 * width
                )
            )
    for idx in upper:
        if idx + 1 < len(residual):
            outcomes.append(
                float(
                    np.min(residual[idx + 1 : min(len(residual), idx + horizon + 1)])
                    < q90 - 0.35 * width
                )
            )
    return float(np.mean(outcomes)) if outcomes else 0.0


def shape_features(
    close: Iterable[float], config: ChannelConfig = ChannelConfig()
) -> dict[str, float]:
    """Calculate causal shape features from the last configured window.

    Missing values are dropped only at the beginning of the supplied history.
    A gap inside the history makes the result unavailable because silently
    stitching across a halt can manufacture a channel.
    """
    raw = np.asarray(close, dtype=float).reshape(-1)
    if raw.size:
        good = np.isfinite(raw) & (raw > 0)
        if not good.all() and np.any(good[1:] & ~good[:-1]):
            return {"n": 0.0}
        raw = raw[good]
    if len(raw) < config.min_observations:
        return {"n": float(len(raw))}
    y = np.log(raw[-config.window :])
    n = len(y)
    t = np.arange(n, dtype=float)
    slope = _theil_sen_slope(y)
    centre = float(np.median(y - slope * t))
    residual = y - (centre + slope * t)
    q10, q90 = np.quantile(residual, [0.10, 0.90])
    width = max(float(q90 - q10), 1e-8)
    scale = float(1.4826 * np.median(np.abs(np.diff(y) - np.median(np.diff(y)))))
    scale = max(scale, float(np.std(np.diff(y))), 1e-8)
    upper_n, lower_n, alternate = _touch_statistics(residual, q10, q90)
    repair = _repair_rate(residual, q10, q90)
    # A fitted line is only a useful channel if it explains more than random walk.
    line_r2 = float(1.0 - np.var(residual) / max(np.var(y), 1e-12))
    line_r2 = float(np.clip(line_r2, -1.0, 1.0))
    drift = float(abs(slope) * n / max(width, 1e-8))
    monotonic = float(abs(np.corrcoef(t, y)[0, 1])) if np.std(y) > 1e-12 else 0.0
    ac = [
        np.corrcoef(residual[:-lag], residual[lag:])[0, 1]
        for lag in range(4, min(21, n // 2))
    ]
    oscillation = float(max(0.0, -min(ac))) if ac else 0.0
    return {
        "n": float(n),
        "slope": float(slope),
        "width": width,
        "vol": scale,
        "width_over_vol": width / scale,
        "line_r2": line_r2,
        "drift": drift,
        "monotonic": float(np.nan_to_num(monotonic)),
        "oscillation": float(np.nan_to_num(oscillation)),
        "upper_touches": float(upper_n),
        "lower_touches": float(lower_n),
        "alternate": alternate,
        "repair": repair,
        "recent_boundary_distance": float(
            min(abs(residual[-1] - q10), abs(residual[-1] - q90)) / width
        ),
        "recent_slope": float(np.polyfit(t[-min(10, n) :], y[-min(10, n) :], 1)[0]),
    }


class ChannelDetector:
    """Interpretable detector with optional out-of-sample logistic calibration."""

    def __init__(self, config: ChannelConfig | None = None):
        self.config = config or ChannelConfig()
        self._coef: np.ndarray | None = None
        self._mean: np.ndarray | None = None
        self._std: np.ndarray | None = None
        self._columns = (
            "line_r2",
            "alternate",
            "repair",
            "upper_touches",
            "lower_touches",
            "width_over_vol",
            "drift",
            "monotonic",
        )

    def _score(self, f: dict[str, float]) -> float:
        if f.get("n", 0) < self.config.min_observations:
            return 0.0
        if self._coef is not None:
            x = np.array([f.get(c, 0.0) for c in self._columns], dtype=float)
            x = (x - self._mean) / self._std
            return float(expit(np.r_[1.0, x] @ self._coef))
        touches = min(f.get("upper_touches", 0), f.get("lower_touches", 0))
        balance = min(1.0, touches / max(self.config.min_touches_each_side, 1))
        width_ok = float(
            5.0 <= f.get("width_over_vol", 0) <= self.config.max_width_over_vol
        )
        raw = (
            1.45 * (f.get("alternate", 0) - 0.35)
            + 1.20 * (f.get("repair", 0) - 0.45)
            + 1.10 * (f.get("line_r2", -1) - 0.25)
            + 0.95 * balance
            + 0.95 * min(1.0, f.get("oscillation", 0.0))
            - 2.0 * max(0.0, 0.70 - f.get("oscillation", 0.0) - f.get("alternate", 0.0))
            + 0.35 * width_ok
            - 0.75 * max(0.0, f.get("monotonic", 0) - 0.82)
            - 0.65 * max(0.0, f.get("drift", 0) - 1.5)
        )
        return float(expit(raw))

    def fit(
        self,
        features: Iterable[dict[str, float]],
        labels: Iterable[int],
        steps: int = 500,
    ) -> ChannelDetector:
        """Fit calibration only on labels timestamped before the test window."""
        from scipy.optimize import minimize

        x = np.array(
            [[f.get(c, 0.0) for c in self._columns] for f in features], dtype=float
        )
        y = np.asarray(list(labels), dtype=float)
        if len(x) < 20 or len(x) != len(y) or set(np.unique(y)) - {0.0, 1.0}:
            raise ValueError("fit needs at least 20 binary labelled windows")
        self._mean, self._std = x.mean(0), x.std(0).clip(1e-6)
        z = (x - self._mean) / self._std

        def objective(w):
            p = expit(np.c_[np.ones(len(z)), z] @ w)
            loss = -np.mean(
                y * np.log(p.clip(1e-8)) + (1 - y) * np.log((1 - p).clip(1e-8))
            )
            return loss + 0.01 * np.sum(w[1:] ** 2)

        self._coef = minimize(
            objective,
            np.zeros(z.shape[1] + 1),
            method="L-BFGS-B",
            options={"maxiter": steps},
        ).x
        return self

    def analyze(self, close: Iterable[float]) -> ShapeResult:
        f = shape_features(close, self.config)
        if f.get("n", 0) < self.config.min_observations:
            return ShapeResult(
                "insufficient",
                0.0,
                1.0,
                0.0,
                False,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                0,
                0,
                f,
            )
        p = self._score(f)
        failure = 1.0 - p
        slope, width = f["slope"], f["width"]
        y = np.log(_finite_series(close)[-self.config.window :])
        centre = float(np.median(y - slope * np.arange(len(y))))
        q10, q90 = np.quantile(y - (centre + slope * np.arange(len(y))), [0.10, 0.90])
        upper, lower = (
            float(np.exp(centre + slope * (len(y) - 1) + q90)),
            float(np.exp(centre + slope * (len(y) - 1) + q10)),
        )
        if (
            p < self.config.min_valid_probability
            or f["oscillation"] + f["alternate"] < 0.80
            or f["width_over_vol"] < 5.0
        ):
            state = (
                "random"
                if f["monotonic"] < 0.85
                else ("one_way_up" if slope > 0 else "one_way_down")
            )
            if f["alternate"] > 0.4 and f["repair"] < 0.35:
                state = "broken"
            return ShapeResult(
                state,
                p,
                failure,
                abs(p - 0.5) * 2,
                False,
                upper,
                lower,
                float(np.exp(centre + slope * (len(y) - 1))),
                slope,
                width,
                int(f["upper_touches"]),
                int(f["lower_touches"]),
                f["alternate"],
                f["repair"],
                f,
            )
        if f["oscillation"] < 0.35 or f["repair"] < 0.40:
            state = (
                "forming"
                if min(f["upper_touches"], f["lower_touches"]) < 3
                else "decaying"
            )
        elif abs(slope) < width / max(len(y), 1) * 0.08:
            state = "sideways_channel"
        else:
            state = "up_channel" if slope > 0 else "down_channel"
        return ShapeResult(
            state,
            p,
            failure,
            abs(p - 0.5) * 2,
            True,
            upper,
            lower,
            float(np.exp(centre + slope * (len(y) - 1))),
            slope,
            width,
            int(f["upper_touches"]),
            int(f["lower_touches"]),
            f["alternate"],
            f["repair"],
            f,
        )
