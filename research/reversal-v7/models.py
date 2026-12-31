"""Neural networks, supervised losses and ensemble calibration."""

import numpy as np
import torch
from scipy.optimize import minimize
from scipy.special import logsumexp, softmax
from torch import nn
from torch.nn import functional as F

seeds = (137, 641)


class Rebound(nn.Module):
    def __init__(self):
        super().__init__()
        self.rail = nn.Sequential(
            nn.Linear(240, 48),
            nn.SiLU(),
            nn.Linear(48, 24),
            nn.SiLU(),
            nn.Linear(24, 4),
        )
        self.patch = nn.Sequential(
            nn.Linear(45, 32), nn.SiLU(), nn.Linear(32, 16), nn.SiLU()
        )
        self.state = nn.Sequential(
            nn.Linear(16 * 3 + 9 + 6 + 4, 48),
            nn.SiLU(),
            nn.Dropout(0.15),
            nn.Linear(48, 32),
            nn.SiLU(),
        )
        self.head = nn.Linear(32, 8)
        self.query = nn.Linear(32, 3)
        self.register_buffer("u", torch.arange(60) / 60)

    def forward(self, x, n, z, dist):
        # Learn the two endpoints of a log-channel from history ending t-1 only.
        p = self.rail(n[:, :60].flatten(1))
        lower = p[:, :2] - F.softplus(p[:, 2:])
        upper = p[:, :2] + F.softplus(p[:, 2:])
        h = self.patch(x[:, 1:].reshape(-1, 12, 45))
        s = self.state(
            torch.cat(
                (h.mean(1), h[:, -3:].mean(1), h[:, -1], x[:, -1], z, lower, upper), 1
            )
        )
        y = self.head(s)
        # Pointer over observed lows. Learned location, spread and recency of attention.
        q = self.query(s)
        ptr = -torch.abs(dist * 20 - q[:, 0:1]) * F.softplus(q[:, 1:2]) + q[
            :, 2:3
        ] * torch.linspace(0, 1, 61)
        return y[:, :6], y[:, 6], y[:, 7], ptr.masked_fill(dist > 0, -1e5), lower, upper

    def loss(self, x, n, z, d, y, near, trough, risk):
        prob, drop, median, ptr, lo, hi = self(x, n, z, d)

        def pin(b, obs, tau):
            err = obs - (b[:, 0:1] * (1 - self.u) + b[:, 1:2] * self.u)
            return (tau * err + (-err).relu()).mean()

        rail = pin(lo, n[:, :60, 2], 0.1) + pin(hi, n[:, :60, 1], 0.9)
        return (
            rail
            + F.cross_entropy(prob, y)
            + F.binary_cross_entropy_with_logits(drop, risk)
            + F.l1_loss(median, trough * 20)
            + F.cross_entropy(ptr, near)
        )


class Entry(nn.Module):
    def __init__(self):
        super().__init__()
        self.tape = nn.Sequential(
            nn.Linear(45, 24), nn.SiLU(), nn.Linear(24, 16), nn.SiLU()
        )
        self.idio = nn.Sequential(
            nn.Linear(30, 20), nn.SiLU(), nn.Linear(20, 12), nn.SiLU()
        )
        self.fuse = nn.Sequential(
            nn.Linear(16 * 3 + 12 * 3 + 9 + 6 + 6 + 20, 72),
            nn.SiLU(),
            nn.Dropout(0.18),
            nn.Linear(72, 40),
            nn.SiLU(),
        )
        self.timing = nn.Linear(40, 16)
        self.peak = nn.Linear(40, 6)
        self.aux = nn.Linear(40, 4)

    def forward(self, x, z, r, c):
        def embed(a, encoder):
            h = encoder(a[:, 1:].reshape(len(a), 12, -1))
            return torch.cat([h.mean(1), h[:, -3:].mean(1), h[:, -1], a[:, -1]], 1)

        s = self.fuse(torch.cat([embed(x, self.tape), embed(r, self.idio), z, c], 1))
        return self.timing(s).view(-1, 4, 4), self.peak(s), self.aux(s)

    def loss(self, x, z, r, c, order, y, aux, pair):
        timing, peak, logits = self(x, z, r, c)
        loss = (
            F.cross_entropy(timing.flatten(0, 1), order.flatten())
            + F.cross_entropy(peak, y)
            + F.binary_cross_entropy_with_logits(logits, aux)
        )
        if pair:
            # Contrast opposite path outcomes for the same name in the training split only.
            score = timing[:, 0, 0] - torch.logsumexp(timing[:, 0, 1:], 1)
            s = score.view(-1, 2)
            w = (order[:, 0] == 0).float().view(-1, 2)
            diff = w[:, 0] - w[:, 1]
            loss = loss + (F.softplus(-(s[:, 0] - s[:, 1]) * diff) * diff.abs()).mean()
        return loss


class Confirm(nn.Module):
    def __init__(self):
        super().__init__()
        self.patch = nn.Sequential(
            nn.Linear(30, 24), nn.SiLU(), nn.Linear(24, 16), nn.SiLU()
        )
        self.encoder = nn.Sequential(
            nn.Linear(64 + 24, 64),
            nn.SiLU(),
            nn.Dropout(0.18),
            nn.Linear(64, 32),
            nn.SiLU(),
            nn.Linear(32, 10),
        )

    def forward(self, x, z):
        return self.encoder(
            torch.cat([self.patch(x.reshape(len(x), 4, 30)).flatten(1), z], dim=1)
        )


@torch.no_grad()
def predict(nets, x, z):
    if not isinstance(x, torch.Tensor):
        x = torch.from_numpy(x)
        z = torch.from_numpy(z)
    out = []
    for jj in torch.arange(len(x)).split(512):
        u = torch.cat([jj, jj[-1:].repeat(512 - len(jj))])
        p = torch.stack([net(x[u], z[u]) for net in nets], dim=0)
        out.append(
            torch.cat([p[:, :, :4].softmax(2), p[:, :, 4:].sigmoid()], dim=2).mean(0)[
                : len(jj)
            ]
        )
    return torch.cat(out).numpy().astype("d")


def calibrate(p, y):
    raw = np.log(p[:, :4].clip(1e-9))
    obs = np.eye(4)[y.astype(int)]

    def objective(w):
        u = w[0] * raw + w[1:]
        err = softmax(u, axis=1) - obs
        return (logsumexp(u, axis=1) - (u * obs).sum(1)).sum() + 40 * (
            (w[0] - 1) ** 2 + (w[1:] ** 2).sum()
        ), np.r_[(err * raw).sum(), err.sum(0)] + 80 * (
            w - np.r_[1.0, 0.0, 0.0, 0.0, 0.0]
        )

    res = minimize(
        objective,
        np.array([1.0, 0, 0, 0, 0]),
        method="L-BFGS-B",
        bounds=[(0.05, 3)] + [(None, None)] * 4,
        jac=True,
    )
    assert res.success
    return res.x


def apply(p, weights):
    w = np.asarray(weights)
    return softmax(w[0] * np.log(p[:, :4].clip(1e-9)) + w[1:], axis=1)


def daily_calibrate(raw, y):
    size = raw.shape[1]
    obs = np.eye(size)[y]

    def objective(b):
        u = raw + b
        return (logsumexp(u, axis=1) - (u * obs).sum(1)).sum() + 40 * (b @ b), (
            softmax(u, axis=1) - obs
        ).sum(0) + 80 * b

    res = minimize(objective, np.zeros(size), jac=True, method="L-BFGS-B")
    assert res.success
    return res.x
