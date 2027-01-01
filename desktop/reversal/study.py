"""Global chronological folds. No UI-submitted filenames or executable objects."""

import sys, time, os, platform, importlib.metadata as md
from data import *
from engine import aggregate, decisions, Paths


def code():
    return {
        p.name: digest(p.read_bytes())
        for p in [
            *HERE.glob("*.py"),
            HERE / "protocol.json",
            HERE / "requirements.lock",
        ]
    }


def spec():
    return read(HERE / "protocol.json")


def bench(tables, s, sector=None):
    return [
        aggregate(tables[k][0], 30)
        for k in dict.fromkeys(["SPY", sector])
        if k and k != s and k in tables and len(tables[k][0])
    ]


def group(items, n):
    for i in range(0, len(items), n):
        yield items[i : i + n]


def sample(m, folder, pool, days, info, tick, sector):
    import models

    rows = []
    labels = []
    arrays = {}
    audits = []
    if len(pool) > 10:
        m.map_buckets(m.days[max(0, m.days.index(days[0]) - 32)], days[-1])
    start = m.days[max(0, m.days.index(days[0]) - 32)]
    for batch in group(pool, 6):
        todo = [s for s in batch if not (folder / s / "audit.json").is_file()]
        if todo:
            tick("提取 " + ",".join(todo))
            tables, aud = m.load(
                list(dict.fromkeys(todo + ["SPY"] + ([sector] if sector else []))),
                start,
                days[-1],
            )
            for s in todo:
                tick("逐根回放 " + s)
                v, d, br = tables[s]
                path = folder / s
                path.mkdir(exist_ok=True)
                events = [
                    e
                    for e in decisions(m, s, v, d, br, bench(tables, s, sector))
                    if e["day"] >= days[0]
                ]
                paths = Paths(m, v)
                target = []
                for r in events:
                    label = paths.label(r)
                    if r["signals"] or (r["features"]["dd"] or 0) < -0.04:
                        label.update(
                            delay=paths.label(r, 1),
                            optimistic=paths.label(r, optimistic=True),
                        )
                    alt = paths.label(
                        r, up=1.6 * r["A"] / r["close"], down=r["A"] / r["close"]
                    )
                    label["adaptive"] = {
                        k: alt.get(k) for k in ["status", "y", "label_end"]
                    }
                    target.append(label)
                write(path / "observations.json", events)
                write(path / "labels.json", target)
                np.save(path / "sequence.npy", models.raw(v), allow_pickle=False)
                m.check()
                write(path / "audit.json", next(a for a in aud if a["symbol"] == s))
        for s in batch:
            path = folder / s
            audits.append(read(path / "audit.json"))
            arrays[s] = np.load(
                path / "sequence.npy", mmap_mode="r", allow_pickle=False
            )
            obs = read(path / "observations.json")
            for event in obs:
                for col in ["zones", "patterns", "advanced", "frozen"]:
                    event.pop(col, None)
            rows += obs
            lab = read(path / "labels.json")
            for item in lab:
                for col in ["optimistic", "adaptive", "delay"]:
                    item.pop(col, None)
            labels += lab
    info.update(
        audit=audits,
        bars=sum(a["rows"] for a in audits),
        observations=len(rows),
        episodes=len({r["episode"] for r in rows if not r["episode"].endswith(":0")}),
        touch=sum("触带" in r["signals"] for r in rows),
        stages=sum(bool(r["signals"]) for r in rows),
        quality={
            k: sum(x["status"] == k for x in labels)
            for k in set(x["status"] for x in labels)
        },
    )
    if not rows:
        raise ValueError("无合格决策点，检查交易日、拆股元数据或增加历史")
    return rows, labels, arrays


def distribution(labels):
    out = {}
    for horizon in ["1", "3", "5"]:
        vals = [q[horizon] for q in labels if horizon in q]
        if not vals:
            continue
        out[horizon] = dict(
            n=len(vals),
            positive=sum(i["ret"] > 0 for i in vals) / len(vals),
            broken=sum(i["break"] for i in vals) / len(vals),
            **{
                k: np.quantile([i[k] for i in vals], [0.1, 0.5, 0.9]).tolist()
                for k in ["ret", "mfe", "mae", "draw"]
            },
        )
    return out


def partitions(days, frac, rows, labels):
    n = len(days)
    bounds = [0] + [int(n * f) for f in frac]
    splits = []
    for left, right in zip(bounds, bounds[1:]):
        ids = [
            i
            for i, r in enumerate(rows)
            if days[left] <= r["day"] < days[right - 5]
            and labels[i]["status"] == "确定"
            and labels[i]["label_end"][:10] < days[right]
            and r["j"] >= 389
        ]
        splits.append(np.array(ids, dtype=int))
    for k in range(3):
        later = {rows[i]["episode"] for part in splits[k + 1 :] for i in part}
        splits[k] = np.array(
            [i for i in splits[k] if rows[i]["episode"] not in later], int
        )
    return splits


def fit(m, folder, opts, tick):
    import models as M

    pool = opts["symbols"]
    quick = not opts.get("full")
    days = m.days[-210:] if quick else m.days
    days = [d for d in days if opts.get("from", "") <= d <= opts.get("until", "9999")]
    if len(days) < 135:
        raise ValueError("至少需要135个交易日以隔离验证、校准及测试")
    proto = spec()
    seed = int(opts.get("seed", proto["seed"]))
    start = time.monotonic()
    info = dict(
        protocol=proto,
        code=code(),
        fp=m.fp,
        options=opts,
        seed=seed,
        versions={
            p: md.version(p)
            for p in [
                "numpy",
                "torch",
                "xgboost",
                "lightgbm",
                "scikit-learn",
                "duckdb",
                "pandas",
            ]
        },
        python=platform.python_version(),
        holdout=days[int(0.85 * len(days))],
        folds=[],
    )
    old = read(folder / "manifest.json")
    if old and (
        old["fp"] != m.fp or old["code"] != info["code"] or old["options"] != opts
    ):
        raise ValueError("源、代码或配置已变化，需新建实验")
    write(folder / "manifest.json", info)
    rows, labels, arrays = sample(m, folder, pool, days, info, tick, opts.get("sector"))
    write(folder / "manifest.json", info)

    def windows(ids):
        return np.stack(
            [
                arrays[rows[i]["symbol"]][rows[i]["j"] - 389 : rows[i]["j"] + 1]
                for i in ids
            ]
        )

    keys = list(rows[0]["features"])
    x = np.array([[r["features"][k] for k in keys] for r in rows], dtype=np.float32)
    y = np.array([q.get("y", -1) for q in labels])
    sym = np.array([r["symbol"] for r in rows])
    unseen = pool[-1] if len(pool) >= 4 else ""
    for fold, frac in enumerate(proto["folds"]):
        path = folder / f"fold{fold}"
        path.mkdir(exist_ok=True)
        if (path / "report.json").exists():
            info["folds"].append(read(path / "report.json"))
            continue
        tr, va, ca, te = partitions(days, frac, rows, labels)
        tr, va, ca = [v[sym[v] != unseen] for v in [tr, va, ca]]
        split = lambda ix: dict(
            first=min(rows[i]["at"] for i in ix),
            last=max(rows[i]["at"] for i in ix),
            n=len(ix),
        )
        if min(map(len, [tr, va, ca, te])) < 30 or len(set(y[tr])) < 3:
            raise ValueError("各段样本不足或训练类缺失，仅保留规则观察")
        stats = dict(
            train=split(tr),
            validation=split(va),
            calibration=split(ca),
            test=split(te),
            unseen=unseen,
            models={},
            trainedUntil=days[int(len(days) * frac[2])],
            counts=np.bincount(y[tr], minlength=3).tolist(),
        )
        cap = 3072 if quick else len(tr)
        if len(tr) > cap:
            tr = tr[np.linspace(0, len(tr) - 1, cap, dtype=int)]
        stats["used"] = len(tr)
        import filters

        speed = x[:, keys.index("speed")]
        params = filters.fit(speed[tr])
        prob = np.zeros((len(x), 4))
        for name in pool:
            mask = sym == name
            if mask.any():
                prob[mask] = filters.filter_path(speed[mask], params)
        stats["filter"] = params
        stats["filterTests"] = {}
        for name, test in [
            ("斜率", speed > 0),
            ("HMM", prob[:, 2] > 0.6),
            ("变点", (prob[:, 3] > 0.15) & (speed > 0)),
        ]:
            ids = te[test[te]]
            stats["filterTests"][name] = dict(
                n=len(ids), falseRate=float((y[ids] != 0).mean()) if len(ids) else None
            )
        xbase = x
        x = np.column_stack([xbase, prob])
        keys = keys + ["downHMM", "flatHMM", "upHMM", "changePoint"]
        cut = sorted(set(rows[i]["day"] for i in ca))
        mid = cut[len(cut) // 2]
        cal = np.array(
            [
                i
                for i in ca
                if rows[i]["day"] < mid and labels[i]["label_end"][:10] < mid
            ],
            int,
        )
        hold = np.array([i for i in ca if rows[i]["day"] >= mid], int)
        small = len(cal) < 60 or len(set(y[cal])) < 3
        if small:
            cal = ca
        dates = np.array([rows[i]["day"] for i in te])
        preds = {}
        calpred = {}
        for key in M.ROUTES + [
            "NoKDE",
            "NoVolumeProfile",
            "NoSwing",
            "NoBox",
            "NoRolling",
            "WithHMM",
            "WithChange",
            "NoSupport",
            "NoVolume",
            "NoMomentum",
            "NoResidual",
            "Short",
        ]:
            tick(f"折 {fold + 1}/2 · {key}")
            cols = list(range(len(keys) - 4))
            if key == "WithHMM":
                cols += list(range(len(keys) - 4, len(keys) - 1))
            if key == "WithChange":
                cols.append(len(keys) - 1)
            omit = {
                "NoKDE": "KDE density",
                "NoVolumeProfile": "量价",
                "NoSwing": "摆动",
                "NoBox": "箱底",
                "NoRolling": "滚动",
                "NoSupport": "dist hit hold turn fail KDE 摆动 滚动 箱底 量价 density tests rebound",
                "NoVolume": "rv dev 量价",
                "NoMomentum": "speed accel se kf",
                "NoResidual": "res3 res13 z proxyMissing",
                "Short": "atr dist hit hold turn fail KDE 摆动 滚动 箱底 量价 density tests rebound rv kf res3 res13 z proxyMissing",
            }
            if key in omit:
                cols = [
                    i for i, k in enumerate(keys[:-4]) if k not in omit[key].split()
                ]
            if key == "Drawdown":
                cols = [keys.index(k) for k in ("dd", "vol")]
            dst = path / key
            obj = (
                M.load(dst)
                if (dst / "meta.json").exists()
                else M.train(
                    key,
                    dst,
                    cols,
                    keys,
                    x,
                    y,
                    tr,
                    va,
                    windows,
                    seed,
                    quick,
                    lambda: tick(None),
                    opts.get("device", "cpu"),
                )
            )
            meta, net = obj
            meta["T"] = 1

            def predict(ix):
                return np.concatenate(
                    [
                        M.infer(
                            obj, x[ids], windows(ids) if key in M.SEQUENCE else None
                        )
                        for ids in M.batches(ix)
                    ]
                )

            meta["T"] = M.select_temp(y[cal], predict(cal))
            M.seal(dst, meta)
            obj = M.load(dst)
            p = preds[key] = predict(te)
            if not small:
                calpred[key] = predict(hold)
            stats["models"][key] = dict(
                M.metric(y[te], p),
                T=meta["T"],
                seconds=meta["seconds"],
                peakMB=meta["peakMB"],
                device=meta["device"],
            )
            if key == "LightGBM":
                rng = np.random.default_rng(seed)
                importance = {}
                for col, k in enumerate(keys[:-4]):
                    z = x[te].copy()
                    rng.shuffle(z[:, col])
                    importance[k] = (
                        M.metric(y[te], M.infer(obj, z))["loss"]
                        - stats["models"][key]["loss"]
                    )
                stats["importance"] = importance
        stack = ["Logistic", "LightGBM", "TCN"]
        mix = np.mean([preds[k] for k in stack], axis=0)
        if not small:
            a = M.metric(y[hold], np.mean([calpred[k] for k in stack], axis=0))["loss"]
            stats["fusionAccepted"] = bool(
                a < min(M.metric(y[hold], calpred[k])["loss"] for k in stack)
            )
        preds["Fusion"] = mix
        stats["models"]["Fusion"] = M.metric(y[te], mix)
        stats["pairedControls"] = {
            k: M.paired(y[te], preds["Logistic"], preds[k], dates, seed)
            for k in ["NoSupport", "NoVolume", "NoMomentum", "NoResidual"]
        }
        for name, p in preds.items():
            stats["models"][name]["delta"] = M.paired(
                y[te], p, preds["Drawdown"], dates, seed
            )
            for sub, mask in [
                ("unseen", sym[te] == unseen),
                ("isolated", np.abs(x[te, keys.index("z")]) > 2),
            ]:
                if mask.any():
                    stats["models"][name][sub] = M.metric(y[te][mask], p[mask])["loss"]
        x = xbase
        keys = keys[:-4]
        stats["calibrationStatus"] = "样本不足" if small else "独立时间块 · 温度缩放"
        groups = {}
        for i in tr:
            if (
                "5" in labels[i]
                and labels[i]["5"]["end"][:10] < days[int(frac[0] * len(days))]
            ):
                groups.setdefault(rows[i]["state"], []).append(labels[i])
        stats["distribution"] = {
            k: distribution(v) for k, v in groups.items() if len(v) >= 20
        }
        # Placebo shifts are deterministic and independent of labels. Exact strata
        # match clock, drawdown, volatility and SPY direction on the same test fold.
        rng = np.random.default_rng(seed)
        groups_control = {}
        for i in te:
            feat = rows[i]["features"]
            if feat["dd"] is None or feat["vol"] is None:
                continue
            stratum = (
                round(feat["dd"] * 50),
                round(feat["vol"] * 200),
                feat["clock"],
                feat.get("market", 0) > 0 if feat.get("market") is not None else None,
            )
            shifted = abs(feat["dist"] - rng.choice([-1.0, 1.0])) < 0.3
            cell = groups_control.setdefault(stratum, [[], [], []])
            cell[0 if abs(feat["dist"]) < 0.3 else 1].append(int(y[i] == 0))
            if shifted:
                cell[2].append(int(y[i] == 0))
        matched = [v for v in groups_control.values() if all(v)]
        stats["placebo"] = {
            "strata": len(matched),
            "hit": [float(np.mean([np.mean(v[k]) for v in matched])) for k in range(3)]
            if matched
            else [],
        }
        diagnostics = []
        for horizon in ["1", "3", "5"]:
            matched = [
                (
                    labels[i][horizon]["ret"],
                    stats["distribution"][rows[i]["state"]][horizon]["ret"],
                )
                for i in te
                if horizon in labels[i]
                and rows[i]["state"] in stats["distribution"]
                and horizon in stats["distribution"][rows[i]["state"]]
            ]
            if matched:
                ret, qq = map(np.array, zip(*matched))
                diff = ret[:, None] - qq
                diagnostics.append(
                    dict(
                        day=horizon,
                        n=len(ret),
                        coverage=float(((ret >= qq[:, 0]) & (ret <= qq[:, 2])).mean()),
                        pinball=np.maximum(
                            diff * [0.1, 0.5, 0.9], diff * [-0.9, -0.5, -0.1]
                        )
                        .mean(0)
                        .tolist(),
                    )
                )
        stats["intervals"] = diagnostics
        stats["drift"] = {
            "dd": float(np.nanmean(x[te, 0]) - np.nanmean(x[tr, 0])),
            "positiveRate": float((y[te] == 0).mean() - (y[tr] == 0).mean()),
            "calibrationGap": float(
                preds["Drawdown"][:, 0].mean() - (y[te] == 0).mean()
            ),
        }
        stats["failures"] = [
            dict(at=rows[i]["at"], symbol=rows[i]["symbol"], y=int(y[i]))
            for i in te
            if "局部转涨" in rows[i]["signals"] and y[i] != 0
        ][:30]
        write(
            path / "oof.json",
            [
                dict(
                    at=rows[i]["at"],
                    symbol=rows[i]["symbol"],
                    state=rows[i]["state"],
                    y=int(y[i]),
                    p={k: z[j].tolist() for k, z in preds.items()},
                )
                for j, i in enumerate(te)
            ],
        )
        m.check()
        write(path / "report.json", stats)
        info["folds"].append(stats)
        write(folder / "manifest.json", info)
    info["seconds"] = round(time.monotonic() - start, 2)
    info["sizeMB"] = round(
        sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()) / 1e6, 2
    )
    info["complete"] = True
    m.check()
    write(folder / "manifest.json", info)
    return info
