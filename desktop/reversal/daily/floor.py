"""Unsupervised channel and conditional edge experts, using completed bars only."""

import numpy as np
from pathlib import Path
from data import read

cfg = read(Path(__file__).with_name("bottom.json"))
W = cfg["window"]
CHANNELS = ("下行通道", "箱体", "上行通道")
POSITIONS = ("下沿", "中部", "上沿")


def inputs(f):
    # Two coarse summaries of the entire prior path. The probe day has no vote
    # in determining the pre-existing regime. No hand-set band or hit count.
    c = np.log(f.close.to_numpy())
    history = np.lib.stride_tricks.sliding_window_view(np.r_[np.full(W, np.nan), c], W)[
        :-1
    ]
    mid = history.mean(1)
    scale = history.std(1).clip(1e-6)
    z = (history - mid[:, None]) / scale[:, None]
    trend = np.column_stack(
        [
            z[:, -20:].mean(1) - z[:, :20].mean(1),
            z[:, -10:].mean(1) - z[:, 20:30].mean(1),
        ]
    )
    t = np.arange(W) - (W - 1) / 2
    b = (z * t).sum(1) / (t @ t)
    # Empirical location of today's low among prior lows. Keep flat boxes in
    # price space and compare parallel trajectories after detrending for trends.
    lows = np.log(f.low.to_numpy())
    reference = np.lib.stride_tricks.sliding_window_view(
        np.r_[np.full(W, np.nan), lows], W
    )[:-1]
    residual = reference - lows[:, None]
    low = (residual <= 0).mean(1)
    along = (residual + b[:, None] * scale[:, None] * np.arange(W, 0, -1) <= 0).mean(1)
    coords = np.column_stack([trend, along, low, along]).clip(-6, 6)
    prev = f.close.shift()
    a = f.atr
    features = np.column_stack(
        [
            (f.open - prev) / a,
            (f.high - prev) / a,
            (f.low - prev) / a,
            (f.close - prev) / a,
            np.log(f.volRatio),
            np.log(f.close),
            (f.close - f.low.rolling(2).min()) / a,
            (f.low - f.low.shift()) / a,
        ]
    )
    contiguous = f.close.rolling(W + 1).count().eq(W + 1).to_numpy()
    ix = np.flatnonzero(
        contiguous & np.isfinite(coords).all(1) & np.isfinite(features).all(1)
    )
    return ix, coords[ix], features


def sequences(features, ix):
    seq = np.lib.stride_tricks.sliding_window_view(features, W, axis=0)[
        ix - W + 1
    ].copy()
    close = seq[:, 5, :]
    seq[:, 5, :] = (close - close.mean(1, keepdims=True)) / close.std(
        1, keepdims=True
    ).clip(1e-6)
    return seq.clip(-8, 8).astype("f")


def mixture(x):
    from sklearn.mixture import GaussianMixture

    # Shared covariance keeps the extreme components ordered in the tails.
    model = GaussianMixture(
        3,
        covariance_type="tied",
        reg_covar=1e-4,
        random_state=cfg["seed"],
        n_init=2,
        max_iter=150,
    ).fit(x)
    order = np.argsort(model.means_[:, 0])
    means = model.means_[order]
    w = model.precisions_ @ means.T
    bias = np.log(model.weights_[order]) - 0.5 * (means * w.T).sum(1)
    return w, bias, means


def soft(x):
    p = np.exp(x - x.max(1, keepdims=True))
    return p / p.sum(1, keepdims=True)


def learn_structure(x):
    w, b, centers = mixture(x[:, :2])
    result = dict(gate=w, gateBias=b, centers=centers)
    label = (x[:, :2] @ w + b).argmax(1)
    for k in range(3):
        w, b, m = mixture(x[label == k, 2 + k : 3 + k])
        result[f"edge{k}"] = w
        result[f"edgeBias{k}"] = b
        result[f"levels{k}"] = m
    return result


def classify(w, x):
    gate = soft(x[:, :2] @ w["gate"] + w["gateBias"])
    label = gate.argmax(1)
    edge = np.empty_like(gate)
    for k in range(3):
        ix = label == k
        edge[ix] = soft(x[ix, 2 + k : 3 + k] @ w[f"edge{k}"] + w[f"edgeBias{k}"])
    return gate, edge


def outcomes(f):
    # Fixed reference, known by t. Unique labels: held and rallied, held only, undercut.
    base = f.low.rolling(2).min()
    lo = f.low.rolling(3).min().shift(-3)
    end = f.close.shift(-3)
    entry = f.open.shift(-1)
    valid = (
        (f.close.rolling(3).count().shift(-3) == 3)
        & lo.notna()
        & entry.notna()
        & base.notna()
        & f.atr.notna()
    )
    return np.where(
        valid,
        np.select(
            [
                lo < base - 0.25 * f.atr,
                (end >= base + f.atr) & (end >= entry + 0.35 * f.atr),
            ],
            [2, 0],
            1,
        ),
        -1,
    ).astype(int)


def describe(gate, edge, p=None):
    k = int(np.argmax(gate))
    j = int(np.argmax(edge))
    decision = int(np.argmax(p)) if p is not None else None
    state = (
        ("短底候选", "反弹不足", "再探低风险")[decision]
        if decision is not None
        else ("下沿观察", "中部运行", "上沿观察")[j]
    )
    return dict(
        channel=CHANNELS[k],
        position=POSITIONS[j],
        regime=gate,
        edge=edge,
        setup=j == 0,
        alert=decision == 0,
        state=state,
        p=p,
    )
