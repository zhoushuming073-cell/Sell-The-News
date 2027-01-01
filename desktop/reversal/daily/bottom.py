"""Daily bottom model deployment with its own immutable forward book."""

from pathlib import Path
import datetime as dt
import json
import shutil
import sqlite3
import numpy as np
from data import digest, read, write, NY
from daily.bars import load
from daily.floor import inputs, sequences, classify, outcomes, describe


def signature():
    return digest(
        b"".join(
            (Path(__file__).parent / f).read_bytes()
            for f in [
                "bottom.json",
                "bars.py",
                "floor.py",
                "bottom_fit.py",
                "timing.py",
                "learn.py",
            ]
        )
    )


def publish(home, m, tables, days, progress, reference):
    from daily.bottom_fit import cfg, fit

    sig = signature()
    path = home / "bottom" / dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    path.mkdir(parents=True)
    shutil.copytree(
        Path(__file__).parent,
        path / "src",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    unseen = [s for s in cfg["holdout"] if s not in tables]
    training = [s for s in cfg["extra"] if s not in tables and s not in unseen]
    progress("准备通道样本")
    r = fit(
        tables,
        load(m, unseen, days) if unseen else None,
        days,
        path,
        progress,
        reference,
        load(m, training, days) if training else {},
    )
    if signature() != sig:
        raise ValueError("短底模型已更新，请重试")
    m.check()
    r.update(
        key=path.name,
        asof=days[-1],
        fp=m.fp,
        signature=sig,
        created=dt.datetime.now(NY).isoformat(),
        weights=digest((path / "weights.npz").read_bytes()),
    )
    write(path / "summary.json", r)
    write(path.parent / "active.json", path.name)
    return r


def active(home):
    k = read(home / "bottom/active.json", "")
    if k.isdigit():
        r = read(home / "bottom" / k / "summary.json")
        if r and r["signature"] == signature():
            return r


def ledger(home):
    (home / "bottom").mkdir(exist_ok=True, parents=True)
    c = sqlite3.connect(home / "bottom/forward.sqlite", timeout=10)
    c.execute("""create table if not exists checks(
        symbol text,day text,created text,version text,context text,body text,
        truth integer,graded text,primary key(symbol,day))""")
    return c


def pending(c):
    return [
        s
        for (s,) in c.execute("select distinct symbol from checks where truth is null")
    ]


def context(f, i):
    # Include the raw decision window and all label reference levels, not later bars.
    return digest(
        f[["open", "close", "low", "high", "volume", "factor", "atr", "support", "lo"]]
        .iloc[max(0, i - 60) : i + 1]
        .to_numpy()
        .round(8)
        .tobytes()
    )


def prepare(home, info, c, days, panels, names, at, known_at, tick):
    path = home / "bottom" / info["key"]
    locked = {
        (s, d): json.loads(body)
        for s, d, body, stamp in c.execute(
            "select symbol,day,body,created from checks where day between ? and ?",
            (days[max(0, len(days) - 252)], days[-1]),
        )
        if known_at(stamp, at)
    }
    fresh = {}
    xs = {}
    if not at and days[-1] >= info["asof"]:
        for s, (f, _) in panels.items():
            if s not in names or (s, days[-1]) in locked:
                continue
            ix, coords, raw = inputs(f)
            if len(ix) and ix[-1] == len(f) - 1:
                xs[s] = (coords[-1], sequences(raw, ix[-1:])[0])
    if xs:
        if digest((path / "weights.npz").read_bytes()) != info["weights"]:
            raise ValueError("短底权重校验失败")
        with np.load(path / "weights.npz") as arrays:
            w = dict(arrays)
        coords, seq = map(np.stack, zip(*xs.values()))
        gate, edge = classify(w, coords)
        hit = edge.argmax(1) == 0
        probs = {}
        if hit.any():
            from daily.bottom_fit import predict, restore

            values = predict(
                w, restore(w), seq[hit], np.column_stack([gate, edge])[hit]
            )
            probs = {i: v.tolist() for i, v in zip(np.flatnonzero(hit), values)}
        for i, s in enumerate(xs):
            fresh[s] = describe(gate[i].tolist(), edge[i].tolist(), probs.get(i))
    return locked, fresh, {} if tick else read(path / "oos.json", {})


def freeze(c, info, days, panels, prepared, stamp):
    idx = {d: i for i, d in enumerate(days)}
    labels = {}
    with c:
        for s, d, old in c.execute(
            "select symbol,day,context from checks where truth is null"
        ).fetchall():
            if s not in panels or d not in idx or idx[d] + 3 >= len(days):
                continue
            f = panels[s][0]
            if s not in labels:
                labels[s] = outcomes(f)
            i = idx[d]
            y = int(labels[s][i]) if context(f, i) == old else -1
            c.execute(
                "update checks set truth=?,graded=? where symbol=? and day=? and truth is null",
                (y, stamp, s, d),
            )
        for s, b in prepared[1].items():
            c.execute(
                "insert or ignore into checks values(?,?,?,?,?,?,null,null)",
                (
                    s,
                    days[-1],
                    stamp,
                    info["key"],
                    context(panels[s][0], len(days) - 1),
                    json.dumps(b, ensure_ascii=False),
                ),
            )


def review(c, key):
    all_rows = [
        (json.loads(b), y)
        for b, y in c.execute("select body,truth from checks where version=?", (key,))
    ]
    rows = [(b["alert"], y) for b, y in all_rows if b["setup"]]
    graded = [y for alert, y in rows if alert and y is not None and y >= 0]
    return dict(
        total=len(all_rows),
        tests=len(rows),
        alerts=sum(a for a, y in rows),
        pending=sum(y is None for a, y in rows),
        excluded=sum(y == -1 for a, y in rows),
        n=len(graded),
        rate=graded.count(0) / len(graded) if graded else None,
    )


def enrich(rows, prepared):
    locked, fresh, past = prepared
    for s, bars in rows.items():
        for i, row in enumerate(bars):
            day = row["day"]
            if (s, day) in locked:
                b = dict(locked[s, day], tag="前瞻记录")
            elif i == len(bars) - 1 and s in fresh:
                b = dict(fresh[s], tag="收盘估计")
            else:
                item = past.get(s, {}).get(day)
                if not item:
                    continue
                b = describe(*item)
                b["tag"] = "历史样本外"
            row["bottom"] = b
