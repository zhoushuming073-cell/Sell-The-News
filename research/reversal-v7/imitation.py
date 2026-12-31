"""Causal behavior-cloning baseline for blind human labels.

It is deliberately small and auditable. Posthoc labels are rejected by default,
and the final chronological block is held out instead of tuning on it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ACTIONS = ("buy", "sell", "wait", "pass", "observe")


@dataclass(frozen=True)
class BehaviorClone:
    actions: tuple[str, ...]
    weights: np.ndarray
    intercept: np.ndarray
    train_rows: int
    holdout_rows: int
    feature_version: str = "v7-human-bc-1"

    def predict_proba(self, features):
        x = np.asarray(features, float)
        if x.ndim != 2 or x.shape[1] != self.weights.shape[1]:
            raise ValueError("feature shape mismatch")
        logits = x @ self.weights.T + self.intercept
        logits -= logits.max(1, keepdims=True)
        p = np.exp(logits)
        return p / p.sum(1, keepdims=True)

    def predict(self, features):
        return np.asarray(self.actions)[self.predict_proba(features).argmax(1)]


def _fit(x, y, classes, steps=500):
    mu = x.mean(0)
    sd = x.std(0).clip(1e-6)
    z = (x - mu) / sd
    w = np.zeros((len(classes), x.shape[1]))
    b = np.zeros(len(classes))
    target = np.eye(len(classes))[y]
    for _ in range(steps):
        logits = z @ w.T + b
        logits -= logits.max(1, keepdims=True)
        p = np.exp(logits)
        p /= p.sum(1, keepdims=True)
        w -= 0.08 * ((p - target).T @ z / len(x) + 0.01 * w)
        b -= 0.08 * (p - target).mean(0)
    return w / sd, b - (w / sd) @ mu


def fit_jsonl(
    path: str | Path, *, feature_key="features", label_key="action", allow_posthoc=False
):
    records = [
        json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()
    ]
    if not records:
        raise ValueError("annotation file is empty")
    if not allow_posthoc and any(r.get("mode") == "posthoc" for r in records):
        raise ValueError("posthoc labels cannot train executable behavior model")
    records.sort(
        key=lambda r: (r.get("as_of", r.get("created_at", "")), r.get("sample_id", ""))
    )
    classes = tuple(a for a in ACTIONS if any(r[label_key] == a for r in records))
    if len(classes) < 2:
        raise ValueError("need at least two human actions")
    cut = max(1, int(len(records) * 0.8))
    train = records[:cut]
    hold = records[cut:]
    x = np.asarray([r[feature_key] for r in train], float)
    y = np.asarray([classes.index(r[label_key]) for r in train])
    if not np.isfinite(x).all():
        raise ValueError("features contain non-finite values")
    w, b = _fit(x, y, classes)
    return BehaviorClone(classes, w, b, len(train), len(hold))
