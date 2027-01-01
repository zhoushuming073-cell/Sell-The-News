"""Locked walk-forward protocol for two independent evaluation targets."""

from pathlib import Path
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F
from sklearn.linear_model import LogisticRegression
from data import write, read
from daily.bars import H, W, labels, observe

torch.set_num_threads(2)
SEEDS = (731, 991)
HEADS = ("direction", "risk")
BASE = (
    -1,
    -2,
    -4,
    0,
    1,
)  # drawdown, ATR/price, three-day momentum, linear and log barrier distance


def split(n):
    # Last available t is n-1-H. Calibration targets must mature BEFORE test.
    for start in [n - H - 252 * j for j in (3, 2, 1)] + [n]:
        cal = start - H - 126
        if cal - H < 504:
            raise ValueError("日线历史不足以按时间验证")
        yield cal - H, cal, start - H, start, min(n - H, start + 252)


def sequences(x):
    return np.lib.stride_tricks.sliding_window_view(x.astype("f"), W, axis=0)


def dataset(tables):
    xx = []
    yy = []
    day = []
    sid = []
    for s, a in tables.items():
        f, x = observe(a)
        y = labels(f).to_numpy()[W - 1 :]
        z = sequences(x.to_numpy())
        ok = np.isfinite(z).all(axis=(1, 2)) & np.isfinite(y).all(axis=1)
        if ok.any():
            xx.append(z[ok])
            yy.append(y[ok])
            day.append(np.flatnonzero(ok) + W - 1)
            sid.extend([s] * ok.sum())
    if not xx:
        raise ValueError("自选池缺少连续历史")
    return (
        np.concatenate(xx),
        np.concatenate(yy).astype("i"),
        np.concatenate(day),
        np.array(sid),
    )


class TCN(nn.Module):
    def __init__(self, dim):
        super().__init__()
        self.proj = nn.Conv1d(dim, 12, 1)
        self.blocks = nn.ModuleList(
            [nn.Conv1d(12, 12, 2, dilation=d) for d in (1, 2, 4, 8, 16)]
        )
        self.fc = nn.Linear(12, 5)

    def forward(self, x):
        x = self.proj(x)
        for layer in self.blocks:
            x = x + F.gelu(layer(F.pad(x, (layer.dilation[0], 0))))
        return self.fc(x[:, :, -1])


def train(x, y, seed):
    torch.manual_seed(seed)
    model = TCN(x.shape[1])
    opt = torch.optim.AdamW(model.parameters(), lr=0.002)
    xt = torch.from_numpy(x)
    yt = torch.from_numpy(y).long()
    for epoch in range(4):
        for i in torch.randperm(len(y)).split(512):
            raw = model(xt[i])
            loss = F.cross_entropy(raw[:, :3], yt[i, 0]) + F.cross_entropy(
                raw[:, 3:], yt[i, 1]
            )
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
    return model.eval()


def logits(nets, x):
    with torch.no_grad():
        return np.mean(
            [
                torch.cat(
                    [
                        net(t)
                        for t in torch.from_numpy(np.ascontiguousarray(x)).split(1024)
                    ]
                ).numpy()
                for net in nets
            ],
            axis=0,
        ).astype(float)


def soft(x, t):
    p = np.exp((x - x.max(axis=1, keepdims=True)) / t)
    return p / p.sum(axis=1, keepdims=True)


def loss(y, p):
    return -np.log(p[np.arange(len(y)), y].clip(1.0e-9))


def temp(z, y):
    return min((0.75, 1, 1.25, 1.5, 2, 3, 5), key=lambda t: loss(y, soft(z, t)).mean())


def diff(day, d):
    # Same-day symbols remain in the same block; moving blocks retain label overlap.
    _, i = np.unique(day, return_inverse=True)
    series = np.bincount(i, d) / np.bincount(i)
    n = len(series)
    rng = np.random.default_rng(731)
    starts = rng.integers(0, n, size=(1000, (n + 9) // 10))
    ix = ((starts[:, :, None] + np.arange(10)) % n).reshape(1000, -1)[:, :n]
    return [
        float(series.mean()),
        *np.quantile(series[ix].mean(1), [0.025, 0.975]).tolist(),
    ]


def stats(y, p):
    return dict(
        loss=float(loss(y, p).mean()),
        brier=float(((p - np.eye(p.shape[1])[y]) ** 2).sum(axis=1).mean()),
        accuracy=float((p.argmax(1) == y).mean()),
    )


def passes(folds, intervals, k):
    return (
        len(folds) == 3
        and all(
            f["n"] >= 500
            and all(
                f[k]["tcn"]["loss"] < f[k][b]["loss"]
                and f[k]["tcn"]["brier"] < f[k][b]["brier"]
                for b in ("frequency", "logit")
            )
            for f in folds
        )
        and all(v[2] < 0 for v in intervals[k].values())
    )


def fit(tables, days, path, progress):
    x, y, d, s = dataset(tables)
    folds = []
    dif = {k: dict(frequency=[], logit=[]) for k in HEADS}
    dates = []
    oos = {}
    for j, (tr, cs, ce, ts, te) in enumerate(split(len(days))):
        train_i = np.flatnonzero(d < tr)
        cal = np.flatnonzero((d >= cs) & (d < ce))
        test = np.flatnonzero((d >= ts) & (d < te))
        if len(train_i) < 2000 or len(cal) < 200 or (j < 3 and len(test) < 500):
            raise ValueError("验证样本不足，保留上个版本")
        assert d[train_i].max() + H < cs and d[cal].max() + H < ts
        fold = dict(
            trainEnd=days[tr - 1],
            trainMature=days[tr - 1 + H],
            calStart=days[cs],
            calEnd=days[ce - 1],
            calMature=days[ce - 1 + H],
            train=len(train_i),
            cal=len(cal),
            n=len(test),
        )
        if j < 3:
            fold.update(start=days[ts], end=days[te - 1])
        mean = x[train_i, :, -1].mean(axis=0)[:, None]
        std = x[train_i, :, -1].std(axis=0).clip(0.001)[:, None]
        z = ((x - mean) / std).clip(-6, 6)
        nets = []
        for i, seed in enumerate(SEEDS):
            progress(
                ("样本外验证 " + str(j + 1) + "/3" if j < 3 else "收盘模型")
                + " · "
                + str(i + 1)
                + "/2"
            )
            nets.append(train(z[train_i], y[train_i], seed))
        scores = logits(nets, z[np.r_[cal, test]])
        temps = []
        pred = []
        compare = []
        params = {}
        for col, k in enumerate(HEADS):
            values = scores[:, :3] if col == 0 else scores[:, 3:]
            t = temp(values[: len(cal)], y[cal, col])
            temps.append(t)
            ty = y[test, col]
            p = soft(values[len(cal) :], t)
            b = z[:, BASE, -1]
            lr = LogisticRegression(max_iter=500).fit(b[train_i], y[train_i, col])
            if len(lr.classes_) != p.shape[1]:
                raise ValueError("标签类别不足")

            def logprobs(ix):
                return np.log(lr.predict_proba(b[ix]).clip(1.0e-12))

            bt = temp(logprobs(cal), y[cal, col])
            params[k + "_w"] = lr.coef_ / bt
            params[k + "_b"] = lr.intercept_ / bt
            if j == 3:
                continue
            pred.append(p)
            logit = soft(logprobs(test), bt)
            compare.append(logit)
            freq = np.broadcast_to(np.bincount(y[train_i, col]) / len(train_i), p.shape)
            fold[k] = dict(
                tcn=stats(ty, p),
                frequency=stats(ty, freq),
                logit=stats(ty, logit),
                temperature=t,
            )
            for name, base in [("frequency", freq), ("logit", logit)]:
                dif[k][name].append(loss(ty, p) - loss(ty, base))
        if j == 3:
            np.savez(
                path / "weights.npz",
                mean=mean,
                std=std,
                temps=temps,
                **params,
                **{
                    f"{i}_{key}": v.detach().numpy()
                    for i, net in enumerate(nets)
                    for key, v in net.state_dict().items()
                },
            )
            break
        dates.append(d[test])
        for ix, row in zip(test, np.hstack(pred + compare)):
            oos.setdefault(s[ix], {})[days[d[ix]]] = row.tolist()
        folds.append(fold)
    intervals = {
        k: {
            b: diff(np.concatenate(dates), np.concatenate(v)) for b, v in dif[k].items()
        }
        for k in HEADS
    }
    approved = {k: passes(folds, intervals, k) for k in HEADS}
    write(path / "oos.json", oos)
    return dict(
        folds=folds,
        intervals=intervals,
        approved=approved,
        production=fold,
        samples=len(y),
        symbols=sorted(set(s.tolist())),
        seeds=SEEDS,
    )


def infer(path, x):
    with np.load(path / "weights.npz", allow_pickle=False) as w:
        nets = []
        for i in range(len(SEEDS)):
            net = TCN(x.shape[1])
            net.load_state_dict(
                {k: torch.from_numpy(w[f"{i}_{k}"]) for k in net.state_dict()}
            )
            nets.append(net.eval())
        features = ((x - w["mean"]) / w["std"]).clip(-6, 6)
        z = logits(nets, features)
        base = features[:, BASE, -1]
        raw = base @ w["risk_w"].T + w["risk_b"]
        a = soft(base @ w["direction_w"].T + w["direction_b"], 1)
        b = soft(np.column_stack((np.zeros(len(raw)), raw)), 1)
        return np.hstack(
            [soft(z[:, :3], w["temps"][0]), soft(z[:, 3:], w["temps"][1]), a, b]
        )
