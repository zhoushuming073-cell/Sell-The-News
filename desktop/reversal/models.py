"""Only local, manifest-checked JSON trees/coefficients and non-pickle numpy weights."""

import os, math, time, resource
import numpy as np
from data import read, write, digest
from scipy.special import softmax, logsumexp
from sklearn.metrics import average_precision_score, log_loss, confusion_matrix
from sklearn.linear_model import LogisticRegression
import lightgbm as lgb, xgboost as xgb
import torch
from torch import nn

torch.set_num_threads(2)
SEQUENCE = ["CNN", "TCN", "LSTM"]
ROUTES = ["Frequency", "Rule", "Drawdown", "Logistic", "LightGBM", "XGBoost"] + SEQUENCE


def raw(v):
    prev = v.c.shift().fillna(v.o)
    return np.nan_to_num(
        np.column_stack(
            [np.log(v[c] / prev) for c in "ohlc"]
            + [
                np.log1p(v.v),
                np.log1p(v.n),
                v.w / v.c - 1,
                (v.mm == 0) * 1.0,
                v.mm / 390,
                (v.slot.diff() == 1) * 1.0,
                v.w.notna() * 1.0,
            ]
        ),
        nan=0.0,
        posinf=0.0,
        neginf=0.0,
    ).astype("float32")


class Block(nn.Module):
    def __init__(self, n, d):
        super().__init__()
        self.conv = nn.Conv1d(n, n, 3, dilation=d, padding=2 * d)
        self.crop = d * 2

    def forward(self, x):
        return x + torch.relu(self.conv(x)[:, :, : -self.crop])


class Net(nn.Module):
    def __init__(self, name, n):
        super().__init__()
        self.name = name
        if name == "LSTM":
            self.encoder = nn.LSTM(n, 12, batch_first=True)
        elif name == "CNN":
            self.encoder = nn.Sequential(
                nn.Conv1d(n, 12, 7),
                nn.ReLU(),
                nn.MaxPool1d(3),
                nn.Conv1d(12, 12, 5),
                nn.ReLU(),
            )
        else:
            self.encoder = nn.Sequential(
                nn.Conv1d(n, 12, 1), *[Block(12, 2**k) for k in range(8)]
            )
        self.head = nn.Linear(12, 3)

    def embed(self, x):
        if self.name == "LSTM":
            return self.encoder(x)[0][:, -1]
        z = self.encoder(x.transpose(1, 2))
        return z.mean(-1) if self.name == "CNN" else z[:, :, -1]

    def forward(self, x):
        return self.head(self.embed(x))


def weights(net):
    return {k: v.detach().cpu().numpy().copy() for k, v in net.state_dict().items()}


def restore(net, w):
    net.load_state_dict({k: torch.as_tensor(v) for k, v in w.items()})
    return net


def metric(y, p, days=None):
    y = np.asarray(y, int)
    p = np.asarray(p)
    one = np.eye(3)[y]
    bins = []
    for i in range(10):
        mask = (p[:, 0] >= i * 0.1) & (p[:, 0] < (i + 1) * 0.1)
        if mask.any():
            bins.append(
                [int(mask.sum()), float(p[mask, 0].mean()), float(one[mask, 0].mean())]
            )
    pos = p.argmax(1) == 0
    top = np.argsort(-p[:, 0])[: max(1, len(p) // 10)]
    return dict(
        n=len(y),
        loss=log_loss(y, p, labels=[0, 1, 2]),
        brier=float(((one - p) ** 2).sum(1).mean()),
        pr=float(average_precision_score(one[:, 0], p[:, 0]))
        if one[:, 0].sum()
        else None,
        top=float(one[top, 0].mean()),
        recall=float(pos[y == 0].mean()) if (y == 0).any() else None,
        bins=bins,
        confusion=confusion_matrix(y, p.argmax(1), labels=[0, 1, 2]).tolist(),
    )


def paired(y, p, base, days, seed):
    delta = np.log(
        (base[np.arange(len(y)), y] + 1e-12) / (p[np.arange(len(y)), y] + 1e-12)
    )
    blocks = np.unique(days)
    sg = [delta[np.isin(days, blocks[i : i + 5])] for i in range(0, len(blocks), 5)]
    ix = np.random.default_rng(seed).integers(len(sg), size=(500, len(sg)))
    boot = np.array([x.sum() for x in sg])[ix].sum(1) / np.array(list(map(len, sg)))[
        ix
    ].sum(1)
    return [float(delta.mean()), *np.quantile(boot, [0.025, 0.975]).tolist()]


def temp(p, t):
    return softmax(np.log(np.maximum(1e-10, np.asarray(p, dtype=float))) / t, axis=1)


def select_temp(y, p):
    return (
        float(
            min(
                [0.75, 1, 1.25, 1.5, 2, 3],
                key=lambda t: log_loss(y, temp(p, t), labels=[0, 1, 2]),
            )
        )
        if len(y) >= 60 and len(set(y)) == 3
        else 1.0
    )


def frequencies(y):
    return ((np.bincount(y, minlength=3) + 1) / (len(y) + 3)).tolist()


def seal(path, info):
    info["files"] = {f.name: digest(f.read_bytes()) for f in path.glob("model.*")}
    write(path / "meta.json", info)


def load(path):
    meta = read(path / "meta.json")
    if not meta or meta.get("version") != 1:
        raise ValueError("模型版本不兼容")
    for name, h in meta["files"].items():
        if (
            name not in ("model.json", "model.txt", "model.npz")
            or digest((path / name).read_bytes()) != h
        ):
            raise ValueError("模型文件损坏")
    name = meta["name"]
    net = None
    if name in SEQUENCE:
        net = restore(
            Net(name, len(meta["mean"])),
            np.load(path / "model.npz", allow_pickle=False),
        ).eval()
    elif name == "LightGBM":
        net = lgb.Booster(model_file=str(path / "model.txt"))
    elif name == "XGBoost":
        net = xgb.Booster(params={"nthread": 2})
        net.load_model(path / "model.json")
    return meta, net


def scaled(x, meta):
    return np.nan_to_num(
        (x - np.array(meta["mean"], np.float32)) / np.array(meta["sd"], np.float32)
    ).clip(-12, 12)


def infer(obj, x, seq=None, embed=False):
    meta, net = obj
    key = meta["name"]
    if key in SEQUENCE:
        z = torch.as_tensor(scaled(seq, meta), dtype=torch.float32)
        with torch.no_grad():
            if embed:
                return net.embed(z).numpy()
            p = torch.softmax(net(z), 1).numpy()
    elif key == "Rule":
        p = np.array([meta["rates"][int(i)] for i in x[:, meta["hit"]]])
    elif key == "Frequency":
        p = np.tile(meta["p"], (len(x), 1))
    else:
        z = scaled(x[:, meta["cols"]], meta)
        if key == "LightGBM":
            p = net.predict(z, num_threads=2)
        elif key == "XGBoost":
            p = net.inplace_predict(z)
        else:
            p = softmax(z @ np.array(meta["coef"]).T + meta["bias"], axis=1)
    return temp(p, meta.get("T", 1))


def stats(z):
    mean = np.nanmean(z, axis=0)
    sd = np.nanstd(z, axis=0)
    return dict(
        mean=np.nan_to_num(mean).tolist(), sd=np.where(sd > 1e-7, sd, 1.0).tolist()
    )


def batches(idx, n=64):
    for i in range(0, len(idx), n):
        yield idx[i : i + n]


def train(
    name, path, cols, keys, x, y, tr, va, windows, seed, quick, check, device="cpu"
):
    path.mkdir(exist_ok=True, parents=True)
    start = time.monotonic()
    meta = dict(
        version=1,
        name=name,
        cols=cols,
        keys=keys,
        seed=seed,
        device="cpu",
        train=len(tr),
        validation=len(va),
    )
    rng = np.random.default_rng(seed)
    if name == "Rule":
        hit = keys.index("hit")
        meta.update(
            hit=hit, rates=[frequencies(y[tr][x[tr, hit] == i]) for i in [0, 1]]
        )
    elif name == "Frequency":
        meta["p"] = frequencies(y[tr])
    elif name in SEQUENCE:
        torch.manual_seed(seed)
        n = windows(tr[:1]).shape[2]
        stats_idx = tr[np.linspace(0, len(tr) - 1, min(256, len(tr)), dtype=int)]
        meta.update(stats(windows(stats_idx).reshape(-1, n)))

        def run(dev):
            torch.manual_seed(seed)
            net = Net(name, n).to(dev)
            opt = torch.optim.AdamW(net.parameters(), lr=0.002)
            curve = []
            best = math.inf
            wait = 0

            def tensor(ids):
                return torch.as_tensor(
                    scaled(windows(ids), meta), dtype=torch.float32, device=dev
                )

            for epoch in range(3 if quick else 12):
                net.train()
                loss_train = []
                for ids in batches(rng.permutation(tr)):
                    check()
                    opt.zero_grad()
                    loss = nn.functional.cross_entropy(
                        net(tensor(ids)), torch.tensor(y[ids], device=dev)
                    )
                    loss.backward()
                    nn.utils.clip_grad_norm_(net.parameters(), 1)
                    opt.step()
                    loss_train.append(loss.item())
                net.eval()
                with torch.no_grad():
                    pred = np.concatenate(
                        [
                            torch.softmax(net(tensor(ids)), 1).cpu().numpy()
                            for ids in batches(va)
                        ]
                    )
                loss = log_loss(
                    y[va],
                    pred.astype(float) / pred.astype(float).sum(1, keepdims=True),
                    labels=[0, 1, 2],
                )
                curve.append([float(np.mean(loss_train)), loss])
                if loss < best:
                    best = loss
                    ws = weights(net)
                    wait = 0
                else:
                    wait += 1
                if wait >= 2:
                    break
            meta.update(
                device=dev,
                curve=curve,
                parameters=sum(v.numel() for v in net.parameters()),
                receptive={"CNN": 21, "TCN": 511, "LSTM": 390}[name],
                batch=64,
            )
            return ws

        try:
            w = run(
                "mps"
                if device == "mps" and torch.backends.mps.is_available()
                else "cpu"
            )
        except (NotImplementedError, RuntimeError) as err:
            if device != "mps":
                raise
            meta["fallback"] = type(err).__name__
            w = run("cpu")
        np.savez(path / "model.npz", **w)
    else:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            meta.update(stats(x[tr][:, cols]))
        z = scaled(x[:, cols], meta)
        if name == "LightGBM":
            model = lgb.LGBMClassifier(
                n_estimators=80,
                max_depth=4,
                num_leaves=12,
                min_child_samples=40,
                learning_rate=0.06,
                n_jobs=2,
                random_state=seed,
                verbosity=-1,
            )
            model.fit(
                z[tr],
                y[tr],
                eval_X=z[va],
                eval_y=y[va],
                callbacks=[lgb.early_stopping(8, verbose=False)],
            )
            model.booster_.save_model(str(path / "model.txt"))
            meta["curve"] = model.evals_result_
        elif name == "XGBoost":
            model = xgb.XGBClassifier(
                n_estimators=80,
                max_depth=3,
                learning_rate=0.06,
                early_stopping_rounds=8,
                n_jobs=2,
                random_state=seed,
            )
            model.fit(z[tr], y[tr], eval_set=[(z[va], y[va])], verbose=False)
            model.get_booster()[: model.best_iteration + 1].save_model(
                path / "model.json"
            )
            meta["curve"] = model.evals_result()
        else:
            model = LogisticRegression(alpha=1 / 0.15, max_iter=300).fit(z[tr], y[tr])
            meta.update(coef=model.coef_.tolist(), bias=model.intercept_.tolist())
    meta.update(
        seconds=round(time.monotonic() - start, 3),
        peakMB=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576),
    )
    seal(path, meta)
    return load(path)
