"""Chronological conditional mixture of temporal experts, with an independent calibration period."""

import numpy as np
import torch
from torch import nn
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from daily.bars import observe
from daily.floor import (
    cfg,
    inputs,
    sequences,
    outcomes,
    learn_structure,
    classify,
    soft,
)
from daily.learn import split
from daily.timing import targets, structure, score
from data import read, write


def dataset(tables, days, previous=None, training=False):
    parts = []
    for name, raw in tables.items():
        f, _ = observe(raw)
        ii, x, raw_features = inputs(f)
        if not len(ii):
            continue
        old = (previous or {}).get(name, {})
        buy = np.full(len(ii), np.nan)
        stab = buy.copy()
        if old:
            track = structure(f)
            for k, i in enumerate(ii):
                record = old.get(days[i])
                if record:
                    buy[k] = score(f.iloc[i], track.iloc[i], record["p"])["buy"]
                    stab[k] = record["p"][12]
        entry = np.full(len(ii), -1) if training else targets(f)[ii, 6]
        parts.append(
            (
                x,
                outcomes(f)[ii],
                ii,
                np.full(len(ii), name),
                sequences(raw_features, ii),
                entry,
                buy,
                stab,
            )
        )
    if not parts:
        return None
    return tuple(np.concatenate(v) for v in zip(*parts))


class Experts(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = nn.Sequential(
            nn.Conv1d(8, 16, 5, stride=2),
            nn.SiLU(),
            nn.Conv1d(16, 24, 4, stride=3),
            nn.SiLU(),
            nn.Flatten(),
            nn.Linear(24 * 9, 32),
            nn.SiLU(),
            nn.Dropout(0.2),
        )
        self.heads = nn.ModuleList(
            [
                nn.Sequential(nn.Linear(32 + 24 + 6, 24), nn.SiLU(), nn.Linear(24, 3))
                for _ in range(3)
            ]
        )

    def forward(self, x, g):
        features = torch.cat([self.encoder(x), x[:, :, -3:].flatten(1), g], 1)
        probs = torch.stack([h(features).softmax(-1) for h in self.heads], 1)
        return (probs * g[:, :3, None]).sum(1).clamp(min=1e-8).log()


def train(seq, gate, y):
    torch.manual_seed(cfg["seed"])
    model = Experts()
    opt = torch.optim.AdamW(model.parameters(), lr=0.002, weight_decay=0.02)
    xx = torch.from_numpy(seq)
    gg = torch.tensor(gate, dtype=torch.float32)
    yy = torch.tensor(y, dtype=torch.long)
    for _ in range(5):
        for ii in torch.randperm(len(y)).split(512):
            opt.zero_grad()
            loss = nn.functional.nll_loss(model(xx[ii], gg[ii]), yy[ii])
            loss.backward()
            opt.step()
    return model.eval()


@torch.no_grad()
def logits(net, x, g):
    if not len(x):
        return np.empty((0, 3))
    return np.concatenate(
        [
            net(
                torch.from_numpy(x[i : i + 512]),
                torch.tensor(g[i : i + 512], dtype=torch.float32),
            ).numpy()
            for i in range(0, len(x), 512)
        ]
    )


def restore(w):
    model = Experts()
    model.load_state_dict(
        {name: torch.from_numpy(w["cnn_" + name]) for name in model.state_dict()}
    )
    return model.eval()


def predict(w, net, x, g):
    return soft(logits(net, x, g) @ w["cal"] + w["off"])


def metrics(y, entry, ix):
    a = entry[ix & (entry >= 0)]
    n = int(ix.sum())
    return dict(
        n=n,
        rate=float((y[ix] == 0).mean()) if n else None,
        risk=float((y[ix] == 2).mean()) if n else None,
        entryN=len(a),
        entry=float(a.mean()) if len(a) else None,
    )


def assess(data, p, selected, regime):
    x, y, d, s, seq, entry, buy, stab = data
    ch = regime
    valid = (y >= 0) & np.isfinite(p[:, 0])
    hit = valid & selected

    def m(mask):
        return metrics(y, entry, mask)

    result = dict(
        pool=m(valid),
        selected=m(hit),
        auc=float(roc_auc_score(y[valid] == 0, p[valid, 0])),
        groups={
            key: dict(pool=m(valid & mask), selected=m(hit & mask))
            for key, mask in [
                ("箱体下沿", ch == 1),
                ("下行通道下沿", ch == 0),
                ("上行通道下沿", ch == 2),
            ]
        },
    )
    # First alert per symbol in a five-session window. Subsequent days do not restart the clock.
    independent = selected.copy()
    last = {}
    for i in np.flatnonzero(selected):
        if d[i] - last.get(s[i], -100) <= 5:
            independent[i] = False
        else:
            last[s[i]] = d[i]
    result["first"] = m(independent & valid)
    common = valid & np.isfinite(buy)
    if common.any():
        result["paired"] = {}
        for name, v in [("buy", buy), ("stabilize", stab), ("model", p[:, 0])]:
            ids = np.flatnonzero(common)
            # Descriptive ranking only. Operational alerts use the prior calibration threshold.
            keep = ids[np.argsort(-v[ids], kind="stable")[: len(ids) // 5]]
            result["paired"][name] = dict(
                **m(np.isin(np.arange(len(y)), keep)),
                auc=float(roc_auc_score(y[ids] == 0, v[ids])),
            )
    return result


def fit(tables, holdout, days, path, progress, reference, extra):
    previous = read(reference / "oos.json", {}) if reference else {}
    data = dataset(tables, days, previous)
    other = dataset(holdout, days) if holdout else None
    augmented = dataset(extra, days, training=True)
    # The additional symbols enter training only; test names never enter either fit.
    tx, ty, td, seq = [
        np.concatenate([data[j], augmented[j]]) if augmented else data[j]
        for j in (0, 1, 2, 4)
    ]
    x, y, d, s = data[:4]
    p = np.full((len(y), 3), np.nan)
    regime = np.full(len(y), -1)
    if other:
        hp = np.full((len(other[1]), 3), np.nan)
        hr = np.full(len(hp), -1)
    oos = {}
    folds = []
    for j, (_, _, _, ts, te) in enumerate(split(len(days))):
        ce = ts - cfg["purge"]
        cs = ce - cfg["calibration"]
        tr = cs - cfg["purge"]
        progress(f"学习通道及位置 · {j + 1}/4")
        w = learn_structure(tx[td < tr])
        gates, edges = classify(w, tx)
        g = np.column_stack([gates, edges])
        edge = edges.argmax(1) == 0
        ti = (td < tr) & (ty >= 0) & edge
        ci = (td >= cs) & (td < ce) & (ty >= 0) & edge
        if ti.sum() < 500 or ci.sum() < 90 or len(np.unique(ty[ci])) < 3:
            raise ValueError("可用探底样本不足，保留上次结果")
        assert td[ti].max() + cfg["period"] < cs and td[ci].max() + cfg["period"] < ts
        progress(f"训练三个通道专家 · {j + 1}/4")
        net = train(seq[ti], g[ti], ty[ti])
        cal = LogisticRegression(alpha=2, max_iter=500).fit(
            logits(net, seq[ci], g[ci]), ty[ci]
        )
        w.update(cal=cal.coef_.T, off=cal.intercept_)
        spec = dict(
            train=int(ti.sum()),
            cal=int(ci.sum()),
            trends=np.bincount(gates[ti].argmax(1), minlength=3).tolist(),
            trainEnd=days[tr - 1],
            calStart=days[cs],
            calEnd=days[ce - 1],
            centers=w["centers"].tolist(),
        )
        if j == 3:
            w.update({"cnn_" + k: v.numpy() for k, v in net.state_dict().items()})
            np.testing.assert_allclose(
                predict(w, restore(w), seq[:10], g[:10]),
                predict(w, net, seq[:10], g[:10]),
                atol=1e-6,
            )
            np.savez(path / "weights.npz", **w)
            break
        end = te if j < 2 else len(days) - 1

        def test(a, probs, channels):
            use = np.flatnonzero((a[2] >= ts) & (a[2] < end))
            gate, ed = classify(w, a[0][use])
            channels[use] = gate.argmax(1)
            hit = ed.argmax(1) == 0
            ix = use[hit]
            probs[ix] = predict(w, net, a[4][ix], np.column_stack([gate, ed])[hit])
            return use, gate, ed

        ix, gate, ed = test(data, p, regime)
        if other:
            test(other, hp, hr)
        for i, q, r in zip(ix, gate, ed):
            oos.setdefault(s[i], {})[days[d[i]]] = [
                q.tolist(),
                r.tolist(),
                p[i].tolist() if np.isfinite(p[i, 0]) else None,
            ]
        valid = (d >= ts) & (d < end) & (y >= 0) & np.isfinite(p[:, 0])
        folds.append(
            dict(
                **spec,
                start=days[ts],
                end=days[end - 1],
                pool=metrics(y, data[5], valid),
                selected=metrics(y, data[5], valid & (p.argmax(1) == 0)),
            )
        )
    write(path / "oos.json", oos)

    def report(a, values, channels):
        return assess(
            a, values, np.isfinite(values[:, 0]) & (values.argmax(1) == 0), channels
        )

    result = dict(
        folds=folds,
        production=spec,
        report=report(data, p, regime),
        symbols=sorted(set(s.tolist())),
        extra=sorted(set(augmented[3].tolist())) if augmented else [],
    )
    if other:
        result.update(
            unseen=report(other, hp, hr), holdout=sorted(set(other[3].tolist()))
        )
    return result
