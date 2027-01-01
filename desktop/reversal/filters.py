"""Two causal diagnostics. Parameters fit once on training rows, no smoothed posterior."""

import numpy as np


def fit(z):
    x = np.clip(np.nan_to_num(z), -5, 5)
    mu = np.quantile(x, [0.15, 0.5, 0.85])
    for _ in range(8):
        ids = abs(x[:, None] - mu).argmin(1)
        mu = np.array(
            [x[ids == i].mean() if (ids == i).any() else mu[i] for i in range(3)]
        )
    counts = np.ones((3, 3))
    np.add.at(counts, (ids[:-1], ids[1:]), 1.0)
    return dict(
        mu=mu.tolist(),
        std=[
            max(float(x[ids == i].std()), 0.15) if (ids == i).any() else 0.5
            for i in range(3)
        ],
        P=(counts / counts.sum(1, keepdims=True)).tolist(),
        scale=max(0.15, float(x.std())),
        mean=float(x.mean()),
    )


def filter_path(z, params):
    mu = np.array(params["mu"])
    std = np.array(params["std"])
    p = np.array(params["P"])
    posterior = np.ones(3) / 3
    n = np.arange(65)
    r = np.zeros(65)
    r[0] = 1
    acc = np.zeros(65)
    sigma = np.sqrt(1 + 1 / (1 + n))
    out = []
    hazard = 0.025
    for obs in np.clip(np.nan_to_num(z), -5, 5):
        lp = -0.5 * ((obs - mu) / std) ** 2
        posterior = (posterior @ p) * np.exp(lp - lp.max()) / std
        posterior /= posterior.sum()
        y = (obs - params["mean"]) / params["scale"]
        lik = -0.5 * ((y - acc / (1 + n)) / sigma) ** 2 - np.log(sigma)
        prob = np.exp(lik - lik.max())
        next_r = np.empty_like(r)
        next_r[1:] = r[:-1] * prob[:-1] * (1 - hazard)
        next_r[0] = (hazard + (1 - hazard) * r[-1]) * prob[0]
        r = next_r / max(next_r.sum(), 1e-60)
        acc[1:] = acc[:-1] + y
        out.append([*posterior, float(r[:3].sum())])
    return np.asarray(out)
