"""Isolated multihorizon trials. The legacy ledger remains readable and unmodified."""

import datetime as dt
import json
from pathlib import Path
import shutil
import time
import numpy as np
from data import digest, write, read, NY
from daily.timing import PERIODS, WINDOWS, inputs, targets, score


def signature():
    return digest(
        b"".join(
            (Path(__file__).parent / f).read_bytes()
            for f in ["bars.py", "timing.py", "learn.py", "multi.py", "trial.json"]
        )
    )


def publish(home, m, tables, days, progress, ref):
    from daily.multi import fit

    started = time.monotonic()
    path = home / "timing" / dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    path.mkdir(parents=True)
    sig = signature()
    shutil.copytree(
        Path(__file__).parent,
        path / "src",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    from daily.bars import load

    untrained = [
        s
        for s in read(Path(__file__).with_name("trial.json"))["new_symbols"]
        if s not in tables
    ]
    r = fit(
        tables,
        days,
        path,
        progress,
        ref,
        load(m, untrained, days) if untrained else None,
    )
    if signature() != sig:
        raise ValueError("多周期模型已更新，请重试")
    m.check()
    r.update(
        key=path.name,
        asof=days[-1],
        fp=m.fp,
        signature=sig,
        created=dt.datetime.now(NY).isoformat(),
        seconds=round(time.monotonic() - started, 2),
        weights=digest((path / "weights.npz").read_bytes()),
    )
    write(path / "summary.json", r)
    write(path.parent / "active.json", path.name)
    return r


def active(home):
    k = read(home / "timing" / "active.json", "")
    if not k.isdigit():
        return None
    r = read(home / "timing" / k / "summary.json")
    if r and r["signature"] == signature():
        return r


def ledger(home):
    import sqlite3

    (home / "timing").mkdir(exist_ok=True, parents=True)
    c = sqlite3.connect(home / "timing/forward.sqlite", timeout=10)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS forecasts(
      symbol TEXT, day TEXT, created TEXT, version TEXT, context TEXT, body TEXT,
      PRIMARY KEY(symbol,day));
    CREATE TABLE IF NOT EXISTS outcomes(
      symbol TEXT, day TEXT, horizon INTEGER, graded TEXT, result TEXT,
      PRIMARY KEY(symbol,day,horizon));
    """)
    return c


def pending(c):
    return [
        s
        for (
            s,
        ) in c.execute("""select distinct symbol from forecasts f where not exists
        (select 1 from outcomes o where o.symbol=f.symbol and o.day=f.day and o.horizon=10)""")
    ]


def fingerprint(x, i):
    return digest(np.round(x[i].astype("d"), 6).tobytes())


def settle(c, days, panels, features, stamp):
    # Each horizon matures at its own close. First settled results never change.
    idx = {d: i for i, d in enumerate(days)}
    outcomes = {}
    rows = c.execute("""select f.symbol,f.day,f.context,coalesce(max(o.horizon),0)
        from forecasts f left join outcomes o using(symbol,day)
        group by f.symbol,f.day having coalesce(max(o.horizon),0)<10""").fetchall()
    for sym, d, ctx, last in rows:
        if d not in idx or sym not in panels:
            continue
        i = idx[d]
        for h in PERIODS:
            if h <= last or i + h >= len(days):
                continue
            if sym not in outcomes:
                outcomes[sym] = targets(panels[sym][0])
            ok = fingerprint(features[sym][0], i) == ctx
            values = (
                {
                    str(j): int(outcomes[sym][i, j])
                    for j, n in enumerate(WINDOWS)
                    if n == h
                }
                if ok
                else {}
            )
            c.execute(
                "insert or ignore into outcomes values(?,?,?,?,?)",
                (sym, d, h, stamp, json.dumps(values)),
            )


def review(c, version=None):
    # Never pool different scoring models, even for the same date range.
    total = c.execute(
        "select count(*) from forecasts where (? is null or version=?)",
        (version, version),
    ).fetchone()[0]
    result = []
    for j, h in enumerate(PERIODS):
        n = hit = graded = 0
        groups = {k: {name: [] for name in ("low", "high")} for k in ("buy", "sell")}
        for pred, y in c.execute(
            "select f.body,o.result from forecasts f join outcomes o using(symbol,day) where o.horizon=? and (? is null or f.version=?)",
            (h, version, version),
        ):
            graded += 1
            truth = json.loads(y)
            outcome = truth.get(str(j), -1)
            if outcome < 0:
                continue
            body = json.loads(pred)
            n += 1
            hit += int(body["signal"][j] == outcome)
            if h == 5:
                for key, col in (("buy", "6"), ("sell", "7")):
                    actual = truth.get(col, -1)
                    if actual < 0 or key not in body:
                        continue
                    strength = body[key]
                    if strength < 25 or strength >= 60:
                        groups[key]["low" if strength < 25 else "high"].append(actual)
        row = dict(
            h=h,
            n=n,
            pending=total - graded,
            excluded=graded - n,
            accuracy=hit / n if n else None,
        )
        if h == 5:
            row["grades"] = {
                k: {
                    name: dict(n=len(g), hit=sum(g) / len(g) if g else None)
                    for name, g in grouped.items()
                }
                for k, grouped in groups.items()
            }
        result.append(row)
    return result


def prepare(home, info, c, days, panels, names, at, known_at, tick):
    path = home / "timing" / info["key"]
    last = days[-1]
    locked = {
        (s, d): json.loads(body)
        for s, d, body, stamp in c.execute(
            "select symbol,day,body,created from forecasts where day between ? and ?",
            (days[max(0, len(days) - 252)], last),
        )
        if known_at(stamp, at)
    }
    features = {s: inputs(f, x) for s, (f, x) in panels.items()}
    candidates = {}
    if not at and last >= info["asof"]:
        xx = {
            s: x[-1]
            for s, (x, a) in features.items()
            if s in names and (s, last) not in locked and np.isfinite(x[-1]).all()
        }
        if xx:
            if digest((path / "weights.npz").read_bytes()) != info["weights"]:
                raise ValueError("多周期模型完整性校验失败")
            from daily.multi import infer, pack

            probs, signals = infer(path, np.stack(list(xx.values())))
            for s, p, b in zip(xx, probs, signals):
                obj = pack(p, b)
                obj.update(
                    score(panels[s][0].iloc[-1], features[s][1].iloc[-1], obj["p"])
                )
                candidates[s] = obj
    past = {} if tick else read(path / "oos.json", {})
    return features, locked, candidates, past


def freeze(c, info, days, panels, prepared, stamp):
    features, _, candidates, _ = prepared
    with c:
        settle(c, days, panels, features, stamp)
        for s, fc in candidates.items():
            c.execute(
                "insert or ignore into forecasts values(?,?,?,?,?,?)",
                (
                    s,
                    days[-1],
                    stamp,
                    info["key"],
                    fingerprint(features[s][0], -1),
                    json.dumps(fc, ensure_ascii=False),
                ),
            )


def enrich(rows, prepared):
    features, locked, candidates, past = prepared
    for sym, bars in rows.items():
        anchors = features[sym][1].iloc[-len(bars) :].to_dict("records")
        for i, (r, a) in enumerate(zip(bars, anchors)):
            day = r["day"]
            saved = locked.get((sym, day))
            if saved:
                result = dict(saved, tag="前瞻记录")
            elif i == len(bars) - 1 and sym in candidates:
                result = dict(candidates[sym], tag="收盘估计")
            else:
                data = past.get(sym, {}).get(day, {})
                result = dict(data, tag="历史样本外" if data else "形态评分")
                result.update(score(r, a, data.get("p")))
            r["timing"] = result
