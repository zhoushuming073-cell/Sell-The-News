"""OOF-only human/market fusion."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class FusionFit:
    feature_names: tuple[str, ...]
    weights: tuple[float, ...]
    intercept: float
    fallback_to_market: bool
    validation_rows: int

    def predict(self, x):
        x = np.asarray(x, dtype=float)
        return 1 / (
            1 + np.exp(-np.clip(x @ np.asarray(self.weights) + self.intercept, -40, 40))
        )


def _fit_logistic(x, y, l2=4.0, steps=500):
    if len(x) < 20 or len(np.unique(y)) < 2:
        return np.zeros(x.shape[1]), 0.0
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    mean, scale = x.mean(0), x.std(0).clip(1e-6)
    z = (x - mean) / scale
    weights = np.zeros(z.shape[1])
    intercept = 0.0
    for _ in range(steps):
        p = 1 / (1 + np.exp(-np.clip(z @ weights + intercept, -40, 40)))
        weights -= 0.08 * (z.T @ (p - y) / len(y) + l2 * weights / len(y))
        intercept -= 0.08 * float(np.mean(p - y))
    weights = weights / scale
    return weights, float(intercept - mean @ weights)


def fit_oof(rows, y, folds, states=None, feature_names=()):
    x = np.asarray(rows, float)
    y = np.asarray(y, float)
    folds = np.asarray(folds)
    if x.ndim != 2 or len(x) != len(y) or len(y) != len(folds):
        raise ValueError("OOF arrays have inconsistent lengths")
    if len(feature_names) != x.shape[1]:
        feature_names = tuple(f"x{i}" for i in range(x.shape[1]))

    def fallback(n):
        return FusionFit(
            tuple(feature_names), tuple([1.0] + [0.0] * (x.shape[1] - 1)), 0.0, True, n
        )

    ordered = np.unique(folds)
    if len(x) < 40 or len(np.unique(y)) < 2 or len(ordered) < 2:
        return fallback(0)
    valid = np.isin(folds, ordered[1:])
    if valid.sum() < 20:
        return fallback(int(valid.sum()))
    weights, intercept = _fit_logistic(x[valid], y[valid])
    market = 1 / (1 + np.exp(-np.clip(x[valid, 0], -40, 40)))
    fused = 1 / (1 + np.exp(-np.clip(x[valid] @ weights + intercept, -40, 40)))
    fallback_flag = (
        np.mean((fused - y[valid]) ** 2) >= np.mean((market - y[valid]) ** 2) - 1e-4
    )
    if fallback_flag:
        weights = np.eye(1, x.shape[1], 0).ravel()
        intercept = 0.0
    return FusionFit(
        tuple(feature_names),
        tuple(weights),
        float(intercept),
        bool(fallback_flag),
        int(valid.sum()),
    )
