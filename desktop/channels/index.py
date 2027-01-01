"""Daily as-of signals. The model accepts only trailing OHLCV windows.

Neither portfolio rules, fills, feedback nor future outcomes live in this database.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import json
import re
import sqlite3
from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
from threadpoolctl import threadpool_limits

from . import models, point
from .security import NORMAL, decide

ROOT = Path(__file__).parent
NY = ZoneInfo("America/New_York")
SCHEMA = """
CREATE TABLE signals(
  day TEXT NOT NULL,symbol TEXT NOT NULL,n_bars INTEGER NOT NULL, v0 TEXT NOT NULL,close REAL,
  v0_lo0 REAL,v0_lo REAL,v0_hi0 REAL,v0_hi REAL,v0_close_pos REAL,v0_score REAL,
  v18_side TEXT,v18_quality REAL,v18_pass INTEGER NOT NULL,v18_signal INTEGER NOT NULL,v18_first INTEGER NOT NULL,
  v18_lo REAL,v18_mid REAL,v18_hi REAL,v18_slope REAL,v18_hit REAL,v18_brief REAL,v18_failed REAL,
  v19_shape REAL,v19_entry REAL,v19_signal INTEGER NOT NULL,v19_first INTEGER NOT NULL,
  asset_id TEXT NOT NULL,kind TEXT NOT NULL,known TEXT,profile BLOB,beta REAL, PRIMARY KEY(day,symbol)
) WITHOUT ROWID;
CREATE TABLE prices(symbol TEXT,day TEXT,open REAL,high REAL,low REAL,close REAL,volume INTEGER,
 PRIMARY KEY(symbol,day)) WITHOUT ROWID;
CREATE TABLE names(asset_id TEXT PRIMARY KEY,company TEXT) WITHOUT ROWID;
CREATE TABLE sessions(day TEXT PRIMARY KEY,scanned INTEGER,missing INTEGER,unmatched INTEGER,raw_count INTEGER);
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
"""


def universe():
    with (ROOT / "universe.csv").open() as f:
        return {r["symbol"]: r["company"] for r in csv.DictReader(f)}


def source_path(data):
    source = data / "source"
    folder = (
        Path(source.read_text().strip())
        if source.is_file()
        else Path.home() / "QuantData/US_Equities"
    )
    return folder if (folder / "daily_bars_all").exists() else folder / "parquet"


def bar_paths(folder, raw=False):
    return sorted(
        (folder / ("daily_bars_raw" if raw else "daily_bars_all")).glob(
            "year=*/data_*.parquet"
        )
    )


def prices_manifest(folder):
    files = (
        bar_paths(folder)
        + bar_paths(folder, True)
        + [
            folder / "calendar/us_trading_calendar.parquet",
            folder / "corporate_actions/corporate_actions.parquet",
        ]
    )
    return [
        [str(f.resolve()), f.stat().st_size, f.stat().st_mtime_ns]
        for f in files
        if f.exists()
    ]


def revision(folder):
    paths = (
        bar_paths(folder)
        + bar_paths(folder, True)
        + [
            folder / "calendar/us_trading_calendar.parquet",
            folder / "corporate_actions/corporate_actions.parquet",
        ]
    )
    paths += sorted((folder / "security_master/snapshots").glob("*.parquet"))
    h = hashlib.sha256(
        repr(
            [
                (str(p), p.stat().st_size, p.stat().st_mtime_ns)
                for p in paths
                if p.exists()
            ]
        ).encode()
    )
    for p in [
        ROOT / "evidence.tsv.gz",
        ROOT / "models/weights.json",
        ROOT / "universe.csv",
        Path(__file__),
        ROOT / "security.py",
        ROOT / "point.py",
        ROOT / "adjustments.py",
        *sorted((ROOT / "models").rglob("*.py")),
    ]:
        h.update(p.read_bytes())
    return h.hexdigest()


def exchange_days(db, folder):
    clock = folder / "calendar/us_trading_calendar.parquet"
    now = dt.datetime.now(NY).strftime("%Y-%m-%d %H:%M:%S")
    paths = bar_paths(folder)
    if not paths:
        raise ValueError("所选行情库没有复权日线")
    # A new annual partition can exist before its first completed session.
    latest = db.execute(
        "select max(trade_date) from read_parquet(?) where volume>0 and adjustment='all'",
        [[str(p) for p in paths[-3:]]],
    ).fetchone()[0]
    raw_paths = bar_paths(folder, True)
    if not raw_paths:
        raise ValueError("行情库缺少原始日线")
    raw_end = db.execute(
        "select max(trade_date) from read_parquet(?) where volume>0 and adjustment='raw'",
        [[str(p) for p in raw_paths[-3:]]],
    ).fetchone()[0]
    if not raw_end or not latest:
        raise ValueError("原始日线和复权行情都需要完成同步")
    latest = min(raw_end, latest)
    days = [
        str(d)
        for (d,) in db.execute(
            "select trade_date from read_parquet(?) where close_time::varchar<=? and trade_date::date<=? order by 1",
            [str(clock), now, latest],
        ).fetchall()
    ]
    if len(days) != len(set(days)) or not days:
        raise ValueError("共享行情交易日历为空或重复")
    return days


class Breaks(dict):
    """Known corporate events and end-of-day identity snapshots have different clocks."""

    def __init__(self, changes, swaps):
        super().__init__((s, sorted(set(ds))) for s, ds in changes.items())
        self.swaps = {s: sorted(set(ds)) for s, ds in swaps.items()}


def roster(db, folder, stop):
    """Last evidence known before each session. No use of today's survivor list."""
    evidence = defaultdict(list)
    with gzip.open(ROOT / "evidence.tsv.gz", "rt") as f:
        for row in f:
            s, d, k, n = row.rstrip("\n").split("\t")
            if d < stop:
                evidence[s].append((d, k, n, ""))
    snapshots = sorted((folder / "security_master/snapshots").glob("assets_*.parquet"))
    # Snapshots are only eligible on sessions after they arrived. Use the
    # source asset ID to detect reuse, never infer an old listing from a new one.
    if snapshots:
        files = [str(p) for p in snapshots if p.name[7:15] <= stop.replace("-", "")]
        if files:
            items = db.execute(
                """with candidates as (
                 select symbol,name,exchange,asset_id,status,is_etf_heuristic,observed_at,
                    count(distinct asset_id) filter(where status='active')
                      over(partition by symbol,observed_at) as live,
                    row_number() over(partition by symbol,observed_at
                      order by (status='active') desc,asset_id,name,exchange,is_etf_heuristic) as seq
                 from read_parquet(?) where substr(observed_at,1,10)<? and asset_id is not null
              )
              select symbol, name, exchange, asset_id,
                     case when live=1 then status else 'inactive' end, is_etf_heuristic,observed_at
              from candidates where seq=1 order by observed_at,symbol""",
                [files, stop],
            ).fetchall()
            seen = {}
            for s, name, ex, sid, status, etf, stamp in items:
                d = stamp[:10]
                if not (s and sid) or seen.get(s) == (d, sid, name, status, ex, etf):
                    continue
                seen[s] = (d, sid, name, status, ex, etf)
                k = (
                    decide(s, name, "etf" if etf else "", "", "snap", ex)[0]
                    if status == "active" and ex not in ("OTC", "OTCBB")
                    else "inactive"
                )
                evidence[s].append((d, k, name, sid))
    for s, ev in evidence.items():
        ev.sort(key=lambda x: (x[0], bool(x[3])))
    changes = defaultdict(list)
    actions = folder / "corporate_actions/corporate_actions.parquet"
    if actions.exists():
        for s, other, kind, when in db.execute(
            """select symbol, related_symbol, action_type,
         greatest(coalesce(effective_date,ex_date,process_date),process_date) as d from read_parquet(?)
         where action_type in ('name_change','cash_merger','stock_merger','stock_and_cash_merger','worthless_removal','redemption')
           and d<=? order by d""",
            [str(actions), stop],
        ).fetchall():
            if s and s != other:
                changes[s].append(when)
                if kind == "name_change" and other:
                    changes[other].append(when)
    swaps = defaultdict(list)
    for s, ev in evidence.items():
        prev = ""
        for d, k, n, sid in ev:
            if not sid or k not in NORMAL:
                continue
            if prev and sid != prev:
                swaps[s].append(
                    (dt.date.fromisoformat(d) + dt.timedelta(days=1)).isoformat()
                )
            prev = sid
    changes["HRI"].append("2016-07-01")
    return evidence, Breaks(changes, swaps)


def active(s, d, evidence, changes):
    # Only direct, dated evidence is accepted. Omit uncertain aliases.
    ev = evidence.get(s, ())
    i = bisect_left(ev, (d,))
    if not i:
        return None
    known, k, n, sid = ev[i - 1]
    epochs = changes.get(s, ())
    b = bisect_right(epochs, d)
    reset = epochs[b - 1] if b else ""
    if known < reset or k not in NORMAL:
        return None
    switches = getattr(changes, "swaps", {}).get(s, ())
    j = bisect_right(switches, d)
    if j:
        reset = max(reset, switches[j - 1])
    return (sid or s + "@" + (reset or "origin"), k, n, known, reset)


def descriptors(x, rows):
    """Unitless shape, support, noise, and lower-edge descriptors. No timestamp or symbol."""
    l = x[:, -40:, 2]
    h = x[:, -40:, 1]
    c = x[:, -40:, 3]
    typical = np.maximum(np.median(h - l, axis=1), 1e-6 * c[:, -1])
    axis = np.linspace(-0.5, 0.5, 40)
    drift = ((c - c.mean(axis=1)[:, None]) @ axis) / (axis @ axis)
    detrend = c - drift[:, None] * axis
    lo = np.quantile(detrend, 0.05, axis=1)[:, None] + drift[:, None] * axis
    hi = np.quantile(detrend, 0.95, axis=1)[:, None] + drift[:, None] * axis
    ix = [i for i, r in enumerate(rows) if r.get("v0_lo") is not None]
    if ix:
        a, b, u, v = np.asarray(
            [[rows[i][j] for j in ("v0_lo0", "v0_lo", "v0_hi0", "v0_hi")] for i in ix]
        ).T
        lo[ix] = np.linspace(a, b, 40, axis=1)
        hi[ix] = np.linspace(u, v, 40, axis=1)
    w = np.maximum(hi - lo, typical[:, None] * 0.25)
    pos = (c - lo) / w
    poslo = (l - lo) / w
    poshi = (h - lo) / w
    smooth = (pos[:, :-2] + pos[:, 1:-1] + pos[:, 2:]) / 3
    move = np.diff(smooth, axis=1)
    dif = np.diff(c, axis=1)
    travel = np.abs(move).sum(axis=1)
    reach = np.exp(-np.abs(poslo) / 0.14)
    roof = np.exp(-np.abs(1 - poshi) / 0.14)
    volatility = np.maximum(np.abs(dif).mean(axis=1), typical * 0.01)
    v = np.column_stack(
        [
            np.log1p(100 * w.mean(axis=1) / c.mean(axis=1)) / 1.5,
            np.log1p(w.mean(axis=1) / typical) / 1.4,
            (lo[:, -1] - lo[:, 0]) / w.mean(axis=1) * 0.45,
            np.std(smooth, axis=1) * 4,
            np.log1p(travel),
            (smooth.max(axis=1) - smooth.min(axis=1)),
            np.max(np.abs(dif), axis=1) / volatility / 4,
            np.max(np.abs(dif), axis=1) / w.mean(axis=1) * 2.5,
            reach[:, :-3].mean(axis=1) * 5,
            roof[:, :-3].mean(axis=1) * 5,
            reach.reshape(-1, 5, 8).max(axis=2).mean(axis=1) * 2,
            roof.reshape(-1, 5, 8).max(axis=2).mean(axis=1) * 2,
            pos[:, -1] * 2,
            poslo[:, -1] * 2,
            poslo[:, -4:].min(axis=1) * 2,
            (pos[:, -1] - pos[:, -5]) * 1.6,
            (pos[:, -1] - pos[:, -2]) * 3,
            (pos[:, -1] - poslo[:, -1]) * 3,
            pos.reshape(-1, 8, 5).mean(axis=2),
        ]
    )
    return np.ascontiguousarray(np.clip(v, -5, 5), dtype="<f4")


def panel(db, folder, days, univ, raw=False):
    years = {d[:4] for d in days}
    files = [str(p) for p in bar_paths(folder, raw) if p.parent.name[5:] in years]
    args = [files, "raw" if raw else "all", days[0], days[-1]]
    subset = ""
    if univ:
        subset = " and symbol in (select unnest(?))"
        args.append(list(univ) + ["SPY"])
    df = db.execute(
        """select symbol,trade_date::varchar as day,open,high,low,close,volume
     from read_parquet(?) where adjustment=? and trade_date between ? and ?"""
        + subset
        + " order by symbol,trade_date",
        args,
    ).fetchdf()
    clock = {d: i for i, d in enumerate(days)}
    if df.duplicated(["symbol", "day"]).any():
        raise ValueError("存在重复股票日，未更新信号库")
    df["t"] = df.day.map(clock)
    if df.t.isna().any():
        raise ValueError("日线与日历未对齐")
    names = set(univ or df.symbol.unique())
    if not univ:
        names = {s for s in names if re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", s)}
    strips = {}
    for s, g in df.groupby("symbol", sort=False):
        if s not in names and s != "SPY":
            continue
        ts = g.t.to_numpy(dtype=int)
        vals = g[["open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
        o, h, l, c, v = vals.T
        valid = (
            np.isfinite(vals).all(axis=1)
            & (vals > 0).all(axis=1)
            & (h >= np.maximum(o, c))
            & (l <= np.minimum(o, c))
        )
        x = np.zeros((len(days), 5))
        x[ts[valid]] = vals[valid]
        has = x[:, 4] > 0
        seq = np.arange(len(days))
        depth = seq - np.maximum.accumulate(np.where(has, -1, seq))
        strips[s] = (x, depth)
    if raw:
        if "SPY" not in strips:
            raise ValueError("原始日线缺少 SPY")
        return sorted(names), strips
    if "SPY" in strips:
        m = strips["SPY"][0][:, 3]
        r = m[1:] / np.maximum(m[:-1], 1e-12) - 1

        def rolling(x):
            cum = np.r_[0.0, np.cumsum(x)]
            return cum[126:] - cum[:-126]

        mr = rolling(r)
        var = rolling(r * r) - mr * mr / 126
        for code, (x, n) in list(strips.items()):
            beta = np.full(len(days), np.nan)
            if len(days) > 126:
                ret = np.where(
                    x[:-1, 3] > 0, x[1:, 3] / np.maximum(x[:-1, 3], 1e-12) - 1, 0
                )
                cov = rolling(r * ret) - mr * rolling(ret) / 126
                beta[126:] = np.where(
                    (n[126:] >= 127) & (strips["SPY"][1][126:] >= 127) & (var > 1e-12),
                    cov / np.maximum(var, 1e-12),
                    np.nan,
                )
            strips[code] = (x, n, beta)
    else:
        raise ValueError("日线缺少 SPY 基准")
    return sorted(names), strips


def generate(folder, dest, market, begin=None, end=None, progress=lambda *a: None):
    """Build to a staging file. Only complete, verified generations replace the reader."""
    begin = begin or ("2016-01-01" if market else "2026-06-01")
    db = duckdb.connect(config={"threads": "2", "memory_limit": "1GB"})
    before = revision(folder)
    sessions = exchange_days(db, folder)
    end = end or sessions[-1]
    sessions = [d for d in sessions if d <= end]
    if not sessions or sessions[-1] < begin:
        raise ValueError("本地行情未覆盖请求区间")
    universe100 = universe()
    evidence, changes = roster(db, folder, end) if market else ({}, {})
    start = bisect_left(sessions, begin)
    days = sessions[max(0, start - 130) :]
    first = days.index(sessions[start])
    progress("读取日线", 0, len(days) - first)
    symbols, prices = panel(db, folder, days, {} if market else universe100, raw=market)
    db.close()
    rolling = None
    if market:
        from .adjustments import events

        progress("按已知公司行动调整滚动窗口", 0, len(days) - first)
        rolling = point.Rolling(days, prices, events(folder, days))
        prices = rolling.prices
    db = sqlite3.connect(dest)
    db.execute("pragma journal_mode=delete")
    db.execute("pragma synchronous=normal")
    db.execute("pragma cache_size=-65536")
    db.executescript(SCHEMA)
    if market:
        db.executescript(point.DDL)
    columns = [row[1] for row in db.execute("pragma table_info(signals)")]
    insert = "insert into signals values(" + ",".join("?" for _ in columns) + ")"
    seen = ({}, {})
    written = set()
    times = range(first, len(days))
    blank = (
        np.zeros((len(days), 5)),
        np.zeros(len(days), dtype=int),
        np.full(len(days), np.nan),
    )
    with db, threadpool_limits(limits=1):
        if rolling:
            rolling.store(db)
        for t in times:
            day = days[t]
            if rolling:
                rolling.advance(t)
            rows = []
            windows = []
            valid = []
            names = {}
            raw = missing = unmatched = 0
            for s in symbols:
                strip, depth, beta = prices.get(s, blank)
                if rolling:
                    strip = rolling.changed.get(s, strip)
                n = int(depth[t])
                raw += int(n > 0)
                if market:
                    if not n:
                        continue
                    meta = active(s, day, evidence, changes)
                    if not meta:
                        unmatched += 1
                        continue
                    sid, kind, name, known, reset = meta
                    if reset:
                        n = min(n, t + 1 - bisect_left(days, reset))
                    if s in rolling.reset:
                        n = min(n, t + 1 - rolling.reset[s])
                else:
                    sid, kind, name, known = "fixed/" + s, "fixed", universe100[s], None
                names[sid] = name
                written.add(s)
                if n >= 60:
                    windows.append(strip[t - 59 : t + 1])
                    valid.append(len(rows))
                else:
                    missing += 1
                rows.append(
                    dict(
                        day=day,
                        symbol=s,
                        n_bars=min(n, 60),
                        v0="insufficient",
                        close=float(strip[t, 3]) if n >= 60 else None,
                        beta=float(beta[t])
                        if n >= 127 and np.isfinite(beta[t])
                        else None,
                        v18_pass=0,
                        v18_signal=0,
                        v19_signal=0,
                        v18_first=0,
                        v19_first=0,
                        asset_id=sid,
                        kind=kind,
                        known=known,
                    )
                )
            for j in range(0, len(windows), 256):
                x = np.asarray(windows[j : j + 256])
                out = models.predict(x)
                desc = descriptors(x, out)
                for k, sc, vec in zip(valid[j : j + 256], out, desc):
                    item = rows[k]
                    item.update(sc, profile=vec.tobytes())
                    for key, last in zip(("v18", "v19"), seen):
                        if sc[key + "_signal"]:
                            item[key + "_first"] = int(
                                t - last.get(item["symbol"], -10) > 3
                            )
                            last[item["symbol"]] = t
            db.executemany("insert or replace into names values(?,?)", names.items())
            db.executemany(insert, ([row.get(k) for k in columns] for row in rows))
            db.execute(
                "insert into sessions values(?,?,?,?,?)",
                (day, len(rows), missing, unmatched, raw),
            )
            progress(day, t - first + 1, len(times))
        for s in sorted(written):
            vals, depth, _ = prices.get(s, blank)
            db.executemany(
                "insert or ignore into prices values(?,?,?,?,?,?,?)",
                (
                    (s, days[i], *map(float, vals[i, :4]), int(vals[i, 4]))
                    for i in np.flatnonzero(depth)
                ),
            )
        meta = dict(
            prices_manifest=prices_manifest(folder),
            market=market,
            source=str(folder.resolve()),
            revision=before,
            created=dt.datetime.now(dt.UTC).isoformat(),
            schema=2,
            weights=json.loads((ROOT / "models/weights.json").read_text()),
            scope="dated ordinary shares incl ADR and REIT"
            if market
            else "retrospective 100",
            retrospective=True,
            firstGap=3,
            priceAdjustment="asof_raw" if market else "all",
            featureVersion=1,
        )
        db.executemany(
            "insert or replace into metadata values(?,?)",
            [(k, json.dumps(v, ensure_ascii=False)) for k, v in meta.items()],
        )
    db.execute("create index if not exists by_symbol on signals(symbol,day)")
    counts = db.execute(
        "select count(*),sum(v18_first),sum(v19_first) from signals"
    ).fetchone()
    if not counts[0] or db.execute("pragma quick_check").fetchone()[0] != "ok":
        raise ValueError("信号库核验失败")
    db.close()
    if revision(folder) != before:
        raise ValueError("计算时行情已更新，请重试")
    return counts


if __name__ == "__main__":
    import sys
    import time

    folder = Path(sys.argv[1])
    dest = Path(sys.argv[2])
    market = dest.name.startswith("market")
    timer = time.time()

    def note(d, i, n):
        if i <= 2 or i % 10 == 0 or i == n:
            print(d, i, n, round(time.time() - timer, 1), flush=True)

    assert not dest.exists()
    print(generate(folder, dest, market, *sys.argv[3:], progress=note))
