from study import *
from search import neighbors


def directory(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9]{14,20}", key):
        raise ValueError("实验编号无效")
    return ROOT / "runs" / key


def runs():
    return sorted(
        [
            p.name
            for p in (ROOT / "runs").glob("*")
            if p.is_dir() and (p / "manifest.json").exists()
        ],
        reverse=True,
    )


def current(key=None):
    key = key or read(ROOT / "active.json")
    if key:
        return directory(key)
    return next(
        (
            directory(k)
            for k in runs()
            if read(directory(k) / "manifest.json").get("complete")
        ),
        None,
    )


def eligible(m, at, key=None):
    p = current(key)
    if not p:
        return None
    info = read(p / "manifest.json")
    if not info or info["fp"] != m.fp or not info.get("complete"):
        return None
    for i in reversed(range(len(info["folds"]))):
        f = info["folds"][i]
        if f["trainedUntil"] <= at[:10]:
            return p / ("fold" + str(i)), f


def predict(m, rr, v, model, key=None):
    if not rr:
        return
    package = eligible(m, rr[-1]["at"], key)
    if not package:
        return
    import models

    if model not in models.ROUTES:
        model = "Drawdown"
    dst, f = package
    if rr[0]["day"] < f["trainedUntil"]:
        older = [r for r in rr if r["day"] < f["trainedUntil"]]
        if older:
            predict(m, older, v, model, key)
    meta, net = models.load(dst / model)
    if "filter" in f:
        from filters import filter_path

        probs = filter_path(
            np.array([r["features"]["speed"] or 0 for r in rr]), f["filter"]
        )
        for r, q in zip(rr, probs):
            if r["day"] >= f["trainedUntil"]:
                r["filters"] = q.tolist()
    xx = np.array(
        [[r["features"].get(k) for k in meta["keys"]] for r in rr], dtype=np.float32
    )
    seq = models.raw(v) if model in models.SEQUENCE else None
    for ids in models.batches(np.arange(len(rr))):
        ids = np.array(
            [
                i
                for i in ids
                if rr[i]["at"][:10] >= f["trainedUntil"] and rr[i]["j"] >= 389
            ],
            dtype=int,
        )
        if len(ids) == 0:
            continue
        pred = models.infer(
            (meta, net),
            xx[ids],
            np.stack([seq[rr[i]["j"] - 389 : rr[i]["j"] + 1] for i in ids])
            if seq is not None
            else None,
        )
        for i, p in zip(ids, pred):
            r = rr[i]
            r["prediction"] = dict(
                p=p.tolist(),
                model=model,
                run=dst.parent.name,
                n=f["used"],
                status=f["calibrationStatus"],
                cut=f["trainedUntil"],
                dist=f["distribution"].get(r["state"], {}),
            )
            if model == "LightGBM":
                contrib = net.predict(
                    models.scaled(xx[[i]], meta), pred_contrib=True, num_threads=2
                )[0][: len(meta["cols"])]
                r["prediction"]["drivers"] = sorted(
                    zip(meta["keys"], contrib.tolist()), key=lambda x: -abs(x[1])
                )[:4]


def bounds(m, o, look):
    until = o.get("at") or m.last + " 16:00"
    if len(until) == 10:
        until += " 16:00"
    dt.datetime.strptime(until, "%Y-%m-%d %H:%M")
    days = [d for d in m.days if d <= until[:10]]
    if not days:
        raise ValueError("所选日期早于行情")
    return days[-look:][0], days[-1], until


def replay(m, o):
    s = symbols([o.get("symbol")])[0]
    search = o.get("op") == "neighbors"
    start, end, at = bounds(m, o, 310 if search else 65)
    sector = next(iter(symbols([o.get("sector")])), None)
    names = list(
        dict.fromkeys(
            [s]
            + (
                symbols(o.get("symbols", []))[:6]
                if search
                else ["SPY"] + ([sector] if sector else [])
            )
        )
    )
    tables, aud = m.load(names, start, end)
    for k, (v, d, br) in tables.items():
        tables[k] = (v[v.stamp <= at], d[d.index <= end], br)
    v, d, br = tables[s]
    if not len(v):
        raise ValueError("该时点无常规行情，请更换代码或日期")
    if search:
        method = o.get("method", "dtw")
        length = max(30, min(780, int(o.get("length", 390))))
        encoder = None
        if method == "TCN":
            pkg = eligible(m, at)
            if not pkg:
                raise ValueError("此时点无已训练 TCN，可改用 DTW")
            from models import load

            encoder = load(pkg[0] / "TCN")
        return neighbors(m, tables, s, at, length, method, encoder)
    rows = decisions(m, s, v, d, br, bench(tables, s, sector))[-260:]
    predict(m, rows, v, o.get("model"))
    width = int(o.get("width", 30))
    if width not in [5, 15, 30, 60]:
        raise ValueError("不支持该周期")
    a = aggregate(v, width).tail(1400)
    return dict(
        bars=[
            dict(
                at=b.stamp,
                open=b.o / b.factor,
                high=b.h / b.factor,
                low=b.l / b.factor,
                close=b.c / b.factor,
                volume=b.v * b.factor,
            )
            for b in a.itertuples()
        ],
        rows=rows,
    )


def scan(m, o, tick):
    pool = o["symbols"]
    start, end, at = bounds(m, o, 60)
    res = []
    skips = []
    audit = []
    sector = o.get("sector")
    if len(pool) > 80:
        m.map_buckets(start, end)
        pool = sorted(pool, key=lambda s: min(m.buckets.get(s, {10000})))
    run_fp = digest(
        json.dumps(
            [m.fp, at, o.get("model"), sector, str(current()), code()], sort_keys=True
        ).encode()
    )
    for batch in group(pool, 12):
        checkpoint = ROOT / "chunks" / run_fp / (digest(str(batch).encode()) + ".json")
        if (
            checkpoint.exists()
            and m.last < m.now.date().isoformat()
            and not o.get("refresh")
        ):
            tick("读取检查点 " + batch[0])
            ck = read(checkpoint)
            res.extend(ck["rows"])
            skips.extend(ck["skips"])
            audit.extend(ck["audit"])
            continue
        first = len(res)
        missing = len(skips)
        tick("扫描 " + batch[0])
        tables, a = m.load(
            list(dict.fromkeys(batch + ["SPY"] + ([sector] if sector else []))),
            start,
            end,
        )
        audit.extend(a[: len(batch)])
        for s in batch:
            v, d, br = tables[s]
            v = v[v.stamp <= at]
            rr = decisions(
                m,
                s,
                v,
                d,
                br,
                bench(tables, s, sector),
                m.days[max(0, m.days.index(end) - 10)],
            )
            if not rr:
                skips.append(s)
                continue
            last = rr[-1]
            last["changed"] = len(rr) > 1 and rr[-2]["state"] != last["state"]
            last["revoked"] = any("撤销止跌" in r["signals"] for r in rr[-13:])
            last["distance"] = last["close"] / last["S"] - 1
            predict(m, rr[-100:], v, o.get("model"))
            res.append(last)
        m.check()
        write(
            checkpoint,
            dict(rows=res[first:], skips=skips[missing:], audit=a[: len(batch)]),
        )
    return dict(
        rows=res,
        skips=skips,
        audit=audit,
        fp=m.fp,
        last=at,
        success=len(res),
        missing=sum(not a["rows"] for a in audit),
        failed=0,
    )
