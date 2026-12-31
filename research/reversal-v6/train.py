"""Refit channel, daily decision and minute confirmation on one purged fold."""

import numpy as np
import torch
from scipy.special import softmax
from torch.nn import functional as F

from models import (
    Confirm,
    Entry,
    Rebound,
    apply,
    calibrate,
    daily_calibrate,
    predict,
    seeds,
)


def fit_channel(inputs, fitix, seed):
    torch.manual_seed(seed)
    net = Rebound()
    opt = torch.optim.AdamW(net.parameters(), lr=0.003)
    sel = torch.from_numpy(fitix)
    for epoch in range(10):
        for batch in sel[torch.randperm(len(sel))].split(512):
            opt.zero_grad(set_to_none=True)
            loss = net.loss(*(u[batch] for u in inputs))
            loss.backward()
            opt.step()
    net.eval()
    return net


def fit_daily(inp, groups, seed):
    torch.manual_seed(seed)
    net = Entry()
    args = [inp[i] for i in [0, 2, 4, 5, 6, 7, 8]]
    opt = torch.optim.AdamW(net.parameters(), lr=0.0025)
    rng = np.random.default_rng(seed)
    for epoch in range(9):
        shuffled = [rng.permutation(g) for g in groups]
        pairs = np.concatenate(
            [np.resize(g, len(g) + len(g) % 2).reshape(-1, 2) for g in shuffled]
        )
        rng.shuffle(pairs)
        for k in torch.from_numpy(pairs.flatten()).split(512):
            opt.zero_grad(set_to_none=True)
            loss = net.loss(*(x[k] for x in args), pair=True)
            loss.backward()
            opt.step()
    return net.eval()


def fit_minute(data, sel, seed):
    ids, x, z, y = data
    torch.manual_seed(seed)
    net = Confirm()
    opt = torch.optim.AdamW(net.parameters(), lr=0.003)
    # One snapshot per origin per epoch, drawn from the complete training rows for that date.
    origins = ids[sel, 0] * (ids[:, 1].max() + 1) + ids[sel, 1]
    order = np.argsort(origins, kind="stable")
    _, start, n = np.unique(origins[order], return_index=True, return_counts=True)
    rng = np.random.default_rng(seed)
    for epoch in range(10):
        jj = sel[order[start + (rng.random(len(n)) * n).astype(int)]]
        rng.shuffle(jj)
        for ix in torch.from_numpy(jj).split(512):
            opt.zero_grad(set_to_none=True)
            out = net(x[ix], z[ix])
            tags = y[ix]
            loss = F.cross_entropy(
                out[:, :4], tags[:, 0].long()
            ) + F.binary_cross_entropy_with_logits(out[:, 4:], tags[:, 1:])
            loss.backward()
            opt.step()
    return net.eval()


@torch.no_grad()
def daily_predictions(bundle, ix, nets):
    """Return rail (log-price scale) and four next-open path probabilities."""
    _, inputs = bundle
    outputs = []
    for rail, gate in zip(nets["channel"], nets["daily"]):
        chunks = []
        for k in torch.from_numpy(np.pad(ix, (0, (-len(ix)) % 512), mode="edge")).split(
            512
        ):
            _, _, _, _, lo, _ = rail(*(inp[k] for inp in inputs[:4]))
            scores, _, _ = gate(*(inputs[j][k] for j in [0, 2, 4, 5]))
            chunks.append(torch.cat([lo[:, 1:2], scores[:, 0].softmax(-1)], dim=1))
        outputs.append(torch.cat(chunks).numpy()[: len(ix)].astype(float))
    p = np.mean(outputs, axis=0)
    return p[:, 0], p[:, 1:]


def refit(bundle, minutes, ds, config):
    tr, cs, ce, start = [
        ds.index(config[k]) for k in ("trainEnd", "calStart", "calEnd", "start")
    ]
    if not (tr + 10 < cs <= ce and ce + 10 < start):
        raise ValueError("Training and calibration outcomes overlap a later period")
    df, inp = bundle
    usable = (df.i <= tr) & (df.y >= 0)
    groups = [g.index.values for _, g in df[usable].groupby("sym")]
    targets = [
        torch.from_numpy(a)
        for a in [
            df.y.values,
            df.near.values,
            df.trough.values.astype("f"),
            (df.worst.values <= -0.05 + 1e-12).astype("f"),
        ]
    ]
    ids, x, z, y = minutes
    sel = np.flatnonzero(ids[:, 1] <= tr)
    cal = np.flatnonzero((ids[:, 1] >= cs) & (ids[:, 1] <= ce))
    j = np.flatnonzero((df.i >= cs) & (df.i <= ce) & (df.y >= 0))
    if not (len(sel) and len(cal) and len(j) and groups):
        raise ValueError("Insufficient history")
    nets = {
        "channel": [
            fit_channel(inp[:4] + targets, np.flatnonzero(usable), seed)
            for seed in seeds
        ],
        "daily": [fit_daily(inp, groups, seed) for seed in seeds],
        "minute": [fit_minute(minutes, sel, seed) for seed in seeds],
    }
    rail, probs = daily_predictions(bundle, j, nets)
    a = df.iloc[j]
    touch = a.low.values <= np.exp(a["mean"].values + a.scale.values * rail)
    if not touch.any():
        raise ValueError("No calibration touches")
    logits = np.log(probs.clip(1e-9))
    bias = daily_calibrate(logits, a.order0.values)
    day_cut = np.quantile(softmax(logits + bias, axis=1)[touch, 0], 0.8)
    p = predict(nets["minute"], x[cal], z[cal])
    w = calibrate(p, y[cal, 0].numpy())
    prob = apply(p, w)
    cut = max(0.0, float(np.quantile(prob[:, 0] - prob[:, 1], 0.75)))
    return nets, dict(
        config,
        day_bias=bias.tolist(),
        day_cut=float(day_cut),
        minute_cal=w.tolist(),
        minute_cut=cut,
    )


def save(path, nets):
    arrays = {
        f"{stage}.{seed}.{key}": v.detach().numpy()
        for stage, models in nets.items()
        for seed, net in zip(seeds, models)
        for key, v in net.state_dict().items()
    }
    np.savez_compressed(path, **arrays)


def load(path, minute_only=False):
    result = {}
    types = (
        {"minute": Confirm}
        if minute_only
        else {"channel": Rebound, "daily": Entry, "minute": Confirm}
    )
    with np.load(path, allow_pickle=False) as weights:
        for stage, cls in types.items():
            result[stage] = []
            for seed in seeds:
                net = cls()
                net.load_state_dict(
                    {
                        k: torch.from_numpy(weights[f"{stage}.{seed}.{k}"])
                        for k in net.state_dict()
                    }
                )
                result[stage].append(net.eval())
    return result


def fit_final(minutes):
    """Uncalibrated research snapshot. Excluded from historical replay."""
    return {
        "minute": [
            fit_minute(minutes, np.arange(len(minutes[0])), seed) for seed in seeds
        ]
    }
