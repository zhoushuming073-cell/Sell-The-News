"""Train or replay a purged walk-forward sequence without the desktop client."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from scipy.special import softmax

from daily import data
from market import Market, pack
from minute import Intraday, K, episodes
from models import apply, predict
from train import daily_predictions, fit_final, load, refit, save

DEFAULT = Path(__file__).parent / "weights"


def candidates(bundle, models, config, block):
    frame = bundle[0]
    ix = np.flatnonzero(frame.day.between(config["start"], config["end"]))
    if not len(ix):
        return None
    out = frame.iloc[ix][["day", "sym", "i", "low", "mean", "scale"]].copy()
    rail, prob = daily_predictions(bundle, ix, models)
    out["lower"] = np.exp(out["mean"] + out.scale * rail)
    out["p_first"] = softmax(np.log(prob.clip(1e-9)) + config["day_bias"], axis=1)[:, 0]
    out["block"] = block
    out["signal"] = (out.low <= out.lower) & (out.p_first >= config["day_cut"])
    return out.drop(columns=["mean", "scale"])


def orders(events, intraday, nets, config):
    """Keep only the first qualifying scheduled print. Never inspect post-entry lows."""
    stock = events.sym.map(intraday.names.index).to_numpy()
    origin = events.i.to_numpy()
    B, D = intraday.B, intraday.D
    fills = {}
    seen = set()
    for lag in (1, 2, 3):
        for k in K:
            idx = np.array(
                [
                    j
                    for j in range(len(events))
                    if j not in fills and origin[j] + lag < D.shape[1]
                ],
                dtype=int,
            )
            idx = idx[intraday.available(stock[idx], origin[idx] + lag, k)]
            if not len(idx):
                continue
            s = stock[idx]
            i = origin[idx]
            d = i + lag
            p = apply(
                predict(nets, *intraday.features(s, i, d, k)), config["minute_cal"]
            )
            score = p[:, 0] - p[:, 1]
            cap = D[s, i, 3] * 1.05
            last = B[s, d, k - 1, 3]
            price = B[s, d, k + 1, 0]
            executable = np.isfinite(B[s, d, k, 0] + price)
            seen.update(idx[executable])
            eligible = (
                (score >= config["minute_cut"])
                & (last <= cap)
                & (price <= cap)
                & executable
            )
            for j in np.flatnonzero(eligible):
                fills[idx[j]] = {"d": d[j], "k": k, "score": score[j], "px": price[j]}
    return fills, seen


def outcome(market, s, i, d, k, px, cost=0.0):
    B, D, nb, T = market.B, market.D, market.nb, len(market.ds)
    if i + 10 >= T:
        return {"status": "pending"}
    slots = slice(k + 1, nb[d])
    if k >= 0 and not np.isfinite(B[s, d, slots, 0]).all():
        return {"status": "incomplete"}
    hi = D[s, d : i + 11, 1].copy()
    lo = D[s, d : i + 11, 2].copy()
    if not np.isfinite(hi + lo).all():
        return {"status": "incomplete"}
    if k >= 0:
        hi[0] = B[s, d, slots, 1].max()
        lo[0] = B[s, d, slots, 2].min()
    hi = hi / px / (1 + cost) - 1
    lo = lo / px / (1 + cost) - 1

    def first(f):
        return f.argmax() if f.any() else 11

    u = first(hi >= 0.05 - 1e-12)
    v = first(lo <= -0.05 + 1e-12)
    order = 0 if u < v else 1 if u > v else 3 if u == 11 else 2
    if k >= 0 and u == v == 0:
        a = np.flatnonzero(B[s, d, slots, 1] / px / (1 + cost) >= 1.05 - 1e-12)[0]
        b = np.flatnonzero(B[s, d, slots, 2] / px / (1 + cost) <= 0.95 + 1e-12)[0]
        order = 0 if a < b else 1 if a > b else 2
    return {
        "status": "scored",
        "hit": int(u < 11),
        "ten": int(hi.max() >= 0.10 - 1e-12),
        "fast": int(u + d <= i + 5),
        "risk": int(v < 11),
        "early": int(v < 3),
        "up1": int(order == 0),
        "dn1": int(order == 1),
        "tie": int(order == 2),
        "finish": D[s, i + 10, 3] / px * (1 - cost) / (1 + cost) - 1,
        "mae": lo.min(),
        "mfe": hi.max(),
    }


def replay(market, bundle, intraday, models, configs, output):
    rows = [candidates(bundle, models[k], c, k) for k, c in configs.items()]
    if not any(row is not None for row in rows):
        raise ValueError("Data do not overlap model windows")
    q = (
        pd.concat([r for r in rows if r is not None])
        .sort_values(["i", "sym"])
        .reset_index(drop=True)
    )
    if q.duplicated(["sym", "i"]).any():
        raise ValueError("Overlapping test windows")
    q.to_csv(output / "daily_predictions.csv", index=False)
    history = []
    for key, events in episodes(q, "signal").groupby("block"):
        fills, seen = orders(events, intraday, models[key]["minute"], configs[key])
        for j, row in enumerate(events.itertuples()):
            s = market.names.index(row.sym)
            record = {
                "sym": row.sym,
                "day": row.day,
                "block": key,
                "repeats": row.repeats,
            }
            if j not in fills:
                record["status"] = (
                    "watch"
                    if row.i + 3 >= len(market.ds)
                    else ("pass" if j in seen else "unavailable")
                )
            else:
                fill = fills[j]
                d, k, px = fill["d"], fill["k"], fill["px"]
                minutes = 570 + 5 * (k + 1)
                record.update(
                    entry=market.ds[d],
                    et=f"{minutes // 60:02d}:{minutes % 60:02d}",
                    price=px / market.D[s, d, 5],
                    score=fill["score"],
                )
                record.update(outcome(market, s, row.i, d, k, px))
            history.append(record)
    if not history:
        print("No qualifying daily signals")
        pd.DataFrame(columns=["sym", "day", "status"]).to_csv(
            output / "episodes.csv", index=False
        )
        return
    out = pd.DataFrame(history).sort_values(["day", "sym"])
    out.to_csv(output / "episodes.csv", index=False)
    print(out.status.value_counts().to_dict())
    valid = out[out.status == "scored"]
    if len(valid):
        print(
            valid[["fast", "hit", "ten", "early", "risk", "finish"]]
            .mean()
            .round(5)
            .to_dict()
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["pack", "train", "replay", "final"])
    parser.add_argument("data", type=Path)
    parser.add_argument("--weights", type=Path, default=DEFAULT)
    parser.add_argument("--output", type=Path, default=Path("results"))
    parser.add_argument("--fold", help="Optional single window, e.g. 2-3")
    args = parser.parse_args()
    if args.action == "pack":
        pack(args.data)
        Market(args.data)
        return
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    full = json.loads((args.weights / "folds.json").read_text())
    configs = {args.fold: full[args.fold]} if args.fold else full
    m = Market(args.data)
    v = Intraday(m)
    args.output.mkdir(parents=True, exist_ok=False)
    if args.action == "final":
        save(args.output / "final.npz", fit_final(v.train_data()))
        return
    bundle = data(m.ds, m.assets, m.names)
    models = {}
    if args.action == "train":
        mins = v.train_data()
        for k, c in configs.items():
            models[k], configs[k] = refit(bundle, mins, m.ds, c)
            save(args.output / (k + ".npz"), models[k])
            print("Trained", k, flush=True)
        (args.output / "folds.json").write_text(json.dumps(configs, indent=2))
    else:
        for k, c in configs.items():
            if c["start"] <= c["calEnd"]:
                raise ValueError("Test must follow calibration")
            models[k] = load(args.weights / (k + ".npz"))
    replay(m, bundle, v, models, configs, args.output)


if __name__ == "__main__":
    main()
