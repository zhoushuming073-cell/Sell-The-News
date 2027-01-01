"""Joint multiscale heads. Calibration and decision costs are separate objects."""

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F
from sklearn.linear_model import LogisticRegression
from daily.timing import PERIODS, WINDOWS, CLASSES, TARGETS, targets, inputs, score
from daily.learn import SEEDS, split, stats, loss, diff, soft
from daily.bars import observe
from data import write, read


def data(tables):
    xx = []
    yy = []
    dd = []
    ss = []
    refs = []
    for sym, a in tables.items():
        f, x = observe(a)
        z, anchors = inputs(f, x)
        valid = np.isfinite(z).all(axis=1)
        ix = np.flatnonzero(valid)
        xx.append(z[ix])
        yy.append(targets(f)[ix])
        dd.append(ix)
        ss.extend([sym] * len(ix))
        refs.extend(
            zip(f.iloc[ix].to_dict("records"), anchors.iloc[ix].to_dict("records"))
        )
    return (
        np.concatenate(xx),
        np.concatenate(yy),
        np.concatenate(dd),
        np.array(ss),
        refs,
    )


def net(dim):
    return nn.Sequential(
        nn.Linear(dim, 96),
        nn.LayerNorm(96),
        nn.SiLU(),
        nn.Dropout(0.15),
        nn.Linear(96, 48),
        nn.SiLU(),
        nn.Linear(48, sum(CLASSES)),
    )


def train(z, y, seed):
    torch.manual_seed(seed)
    model = net(z.shape[1])
    opt = torch.optim.AdamW(model.parameters(), lr=0.002)
    weights = []
    for j, c in enumerate(CLASSES):
        n = np.bincount(y[y[:, j] >= 0, j], minlength=c)
        if min(n) < 10:
            raise ValueError("标签覆盖不足")
        weights.append(torch.tensor(np.sqrt(n.sum() / c / n), dtype=torch.float32))
    x = torch.from_numpy(z)
    t = torch.from_numpy(y).long()
    for epoch in range(8):
        for ix in torch.randperm(len(y)).split(512):
            out = model(x[ix]).split(CLASSES, dim=1)
            l = sum(
                F.cross_entropy(
                    a, t[ix, j], weight=weights[j], ignore_index=-1, reduction="sum"
                )
                for j, a in enumerate(out)
            ) / len(ix)
            opt.zero_grad()
            l.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
    return model.eval()


def raw(nets, x):
    with torch.no_grad():
        return np.mean([m(torch.from_numpy(x)).numpy() for m in nets], axis=0).astype(
            float
        )


def quality(y, signal):
    counts = np.bincount(y * 3 + signal, minlength=9).reshape(3, 3)
    hit = np.diag(counts)
    return dict(
        n=len(y),
        accuracy=float(np.mean(signal == y)),
        recall=(hit / np.maximum(counts.sum(1), 1)).tolist(),
        macro=float(np.mean(2 * hit / np.maximum(counts.sum(1) + counts.sum(0), 1))),
        counts=counts.tolist(),
        share=(counts.sum(0) / len(y)).tolist(),
    )


def decision(logs, bias):
    return (logs + bias).argmax(1)


def thresholds(logs, y):
    # Relative costs only. No re-normalisation of displayed probabilities.
    rel = logs[:, :2] - logs[:, 2, None]
    offsets = -np.quantile(rel, [0.50, 0.60, 0.70, 0.80, 0.90], axis=0)
    candidates = [np.zeros(3)] + [
        np.array([u, d, 0.0]) for u in offsets[:, 0] for d in offsets[:, 1]
    ]
    return max(candidates, key=lambda b: quality(y, decision(logs, b))["macro"])


def baseline(x):
    # Small, low variance structural model; all are measured at the forecast close.
    return x[:, [0, 1, 5, 12, 13, 14, 15, 80, 81, 82, 84, 86, 87]]


def calibrate(z, y, train_x, train_y, cal_x):
    params = {}
    for j, a in enumerate(np.split(z, np.cumsum(CLASSES)[:-1], axis=1)):
        valid = y[:, j] >= 0
        t = y[valid, j]
        if len(t) < 90 or len(np.unique(t)) != CLASSES[j]:
            raise ValueError("校准标签不足")
        lr = LogisticRegression(alpha=2.0, max_iter=500).fit(a[valid], t)
        params[f"w{j}"] = lr.coef_.T
        params[f"b{j}"] = lr.intercept_
        keep = train_y[:, j] >= 0
        reg = LogisticRegression(alpha=10.0, max_iter=500).fit(
            baseline(train_x[keep]), train_y[keep, j]
        )
        params[f"linear{j}"] = reg.coef_.T
        params[f"intercept{j}"] = reg.intercept_
        basic = reg.predict_proba(baseline(cal_x[valid]))
        deep = lr.predict_proba(a[valid])
        # Small grid with shrinkage towards structural evidence.
        weight = min(
            [0.0, 0.25, 0.5, 0.75, 1.0],
            key=lambda w: loss(t, w * deep + (1 - w) * basic).mean() + 0.003 * w * w,
        )
        params[f"blend{j}"] = weight
        if j < 4:
            params[f"cost{j}"] = thresholds(
                np.log((deep * weight + basic * (1 - weight)).clip(1e-9)), t
            )
    return params


def apply(z, params, x):
    probs = []
    signals = []
    for j, a in enumerate(np.split(z, np.cumsum(CLASSES)[:-1], axis=1)):
        logits = a @ params[f"w{j}"] + params[f"b{j}"]
        basic = baseline(x) @ params[f"linear{j}"] + params[f"intercept{j}"]
        w = float(params[f"blend{j}"])
        if j < 4:
            p = w * soft(logits, 1) + (1 - w) * soft(basic, 1)
            probs.append(p)
            signals.append(decision(np.log(p.clip(1e-9)), params[f"cost{j}"]))
        else:
            probs.append(
                w / (1 + np.exp(-logits.clip(-40, 40)))
                + (1 - w) / (1 + np.exp(-basic.clip(-40, 40)))
            )
    probs.append(
        np.maximum(0, np.column_stack((x, np.ones(len(x)))) @ params["ranges"])
    )
    return np.column_stack(probs), np.column_stack(signals)


def infer(path, x):
    with np.load(path / "weights.npz", allow_pickle=False) as p:
        nets = []
        for i in range(len(SEEDS)):
            m = net(x.shape[1])
            m.load_state_dict(
                {k: torch.from_numpy(p[f"{i}_{k}"]) for k in m.state_dict()}
            )
            nets.append(m.eval())
        z = ((x - p["mean"]) / p["std"]).clip(-6, 6)
        return apply(raw(nets, z), p, z)


def evaluate(y, p, s):
    out = {}
    for j, k in enumerate(PERIODS):
        ix = y[:, j] >= 0
        t = y[ix, j]
        a = p[ix, 3 * j : 3 * j + 3]
        out[str(k)] = dict(
            prob=stats(t, a), plain=quality(t, a.argmax(1)), signal=quality(t, s[ix, j])
        )
    for j, k in enumerate(TARGETS):
        ix = y[:, j + 4] >= 0
        t = y[ix, j + 4]
        a = p[ix, 12 + j]
        out[k] = dict(
            n=len(t),
            rate=float(t.mean()),
            brier=float(np.mean((t - a) ** 2)),
            loss=float(loss(t, np.stack([1 - a, a], axis=1)).mean()),
        )
    return out


def pack(prob, signal):
    return dict(p=prob.round(7).tolist(), signal=signal.tolist())


def excursions(tables, d, s):
    values = {}
    for k, a in tables.items():
        f, _ = observe(a)
        op = f.open.shift(-1)
        values[k] = np.column_stack(
            (
                (f.high.rolling(5).max().shift(-5) - op) / f.atr,
                (op - f.low.rolling(5).min().shift(-5)) / f.atr,
            )
        )
    return np.array([values[k][i] for k, i in zip(s, d)])


def fit(tables, days, path, progress, reference=None, unseen=None):
    x, y, d, s, refs = data(tables)
    extent = excursions(tables, d, s)
    if unseen:
        hx, hy, hd, hs, _ = data(unseen)
    blind = []
    folds = []
    all_test = []
    pp = []
    ss = []
    oos = {}
    for j, (_, __, ___, ts, te) in enumerate(split(len(days))):
        # Use the common outer test dates; the longest target dictates both purges.
        ce = ts - max(WINDOWS)
        cs = ce - 126
        tr = cs - max(WINDOWS)
        tri = np.flatnonzero(d < tr)
        cal = np.flatnonzero((d >= cs) & (d < ce))
        # Generate estimates even for currently unmatured outcomes and missing future paths.
        end = len(days) - 1 if j == 2 else te
        test = (
            np.flatnonzero((d >= ts) & (d < end)) if j < 3 else np.array([], dtype=int)
        )
        if len(tri) < 2000 or len(cal) < 200 or (j < 3 and len(test) < 500):
            raise ValueError("多周期训练样本不足")
        assert d[tri].max() + 10 < cs and d[cal].max() + 10 < ts
        mean = x[tri].mean(0)
        std = x[tri].std(0).clip(0.001)
        z = ((x - mean) / std).clip(-6, 6)
        nets = []
        for step, seed in enumerate(SEEDS):
            progress(f"多周期 · 第 {j + 1}/4 组 · {step + 1}/2")
            nets.append(train(z[tri], y[tri], seed))
        params = calibrate(raw(nets, z[cal]), y[cal], z[tri], y[tri], z[cal])
        valid = tri[np.isfinite(extent[tri]).all(axis=1)]
        design = np.column_stack((z[valid], np.ones(len(valid))))
        params["ranges"] = np.linalg.solve(
            design.T @ design + 100 * np.eye(design.shape[1]),
            design.T @ extent[valid].clip(0, 8),
        )
        fold = dict(
            trainEnd=days[tr - 1],
            trainMature=days[tr + 9],
            calStart=days[cs],
            calEnd=days[ce - 1],
            calMature=days[ce + 9],
            train=len(tri),
            cal=len(cal),
        )
        if j == 3:
            np.savez(
                path / "weights.npz",
                mean=mean,
                std=std,
                **params,
                **{
                    f"{i}_{k}": v.numpy()
                    for i, m in enumerate(nets)
                    for k, v in m.state_dict().items()
                },
            )
            break
        p, sig = apply(raw(nets, z[test]), params, z[test])
        if unseen:
            take = np.flatnonzero((hd >= ts) & (hd < end))
            hz = ((hx[take] - mean) / std).clip(-6, 6)
            hp, hsig = apply(raw(nets, hz), params, hz)
            blind.append((hy[take], hp, hsig))
        fold["neuralShare"] = [float(params[f"blend{n}"]) for n in range(len(CLASSES))]
        for idx, a, b in zip(test, p, sig):
            oos.setdefault(s[idx], {})[days[d[idx]]] = pack(a, b)
        fold.update(start=days[ts], end=days[te - 1], metrics=evaluate(y[test], p, sig))
        folds.append(fold)
        all_test.extend(test)
        pp.append(p)
        ss.append(sig)
    write(path / "oos.json", oos)
    ids = np.array(all_test)
    probs = np.vstack(pp)
    signals = np.vstack(ss)
    summary = dict(
        folds=folds,
        production=fold,
        metrics=evaluate(y[ids], probs, signals),
        seeds=SEEDS,
        symbols=sorted(set(s.tolist())),
    )
    if blind:
        summary["unseen"] = dict(
            symbols=sorted(set(hs.tolist())),
            metrics=evaluate(*[np.vstack(t) for t in zip(*blind)]),
        )
    if reference:
        old = read(reference / "oos.json")
        pairs = [
            (i, old[s[a]][days[d[a]]])
            for i, a in enumerate(ids)
            if days[d[a]] in old.get(s[a], {}) and y[a, 2] >= 0
        ]
        use = np.array([i for i, _ in pairs])
        op = np.array([v for _, v in pairs])
        a = ids[use]
        t = y[a, 2]
        prior = op[:, :3]
        now = probs[use, 6:9]
        assert len(use) == sum(len(v) for v in old.values())
        summary["compare"] = dict(
            ref=reference.name,
            old=quality(t, prior.argmax(1)),
            new=quality(t, signals[use, 2]),
            plain=quality(t, now.argmax(1)),
            oldProb=stats(t, prior),
            newProb=stats(t, now),
            delta=diff(d[a], loss(t, now) - loss(t, prior)),
            riskDelta=diff(
                d[a], (probs[use, 16] - y[a, 8]) ** 2 - (op[:, 9] - y[a, 8]) ** 2
            ),
        )
    decision_scores = np.array(
        [
            [v["buy"], v["sell"]]
            for v in (score(*refs[a], b) for a, b in zip(ids, probs))
        ]
    )
    summary["grades"] = {}
    for j, k in enumerate(("buy", "sell")):
        arr = decision_scores[:, j]
        slices = {}
        for title, mask in [
            ("low", arr < 25),
            ("mid", (arr >= 25) & (arr < 60)),
            ("high", arr >= 60),
        ]:
            passed = mask & (y[ids, 6 + j] >= 0)
            target = ids[passed]
            slices[title] = dict(
                n=len(target),
                hit=float(y[target, 6 + j].mean()) if len(target) else None,
                down=float((y[target, 2] == 1).mean()) if len(target) else None,
            )
        summary["grades"][k] = slices
    summary["rangeError"] = np.nanmean(
        np.abs(extent[ids] - probs[:, 17:19]), axis=0
    ).tolist()
    return summary
