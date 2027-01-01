"""Incrementally publish a verified signal dictionary without mutating previous versions.

The runtime and the initial multi-process historical build use the same finalisation.
A new bar is an append only when every input prefix still matches, including dated
security evidence, split adjustments, corporate identity events and the trading clock.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from . import index

ROOT = Path(__file__).resolve().parent


def pipeline():
    h = hashlib.sha256()
    for p in sorted(
        [
            ROOT / n
            for n in (
                "evidence.tsv.gz",
                "universe.csv",
                "security.py",
                "snapshots.py",
                "collisions.py",
                "point.py",
                "adjustments.py",
                "index.py",
                "models/weights.json",
            )
        ]
        + list((ROOT / "models").rglob("*.py"))
    ):
        h.update(p.relative_to(ROOT).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def capture(folder, progress):
    """Signed-off trading calendar plus day-level equality checks for safe incremental use."""
    raw = index.revision(folder)
    with closing(index.duckdb.connect(config={"threads": "2"})) as source:
        clock = index.exchange_days(source, folder)
        evidence, changes = index.roster(source, folder, clock[-1])
        progress("核对股票身份和日线历史", 0, 1)
        marks = defaultdict(list)
        for s, ev in sorted(evidence.items()):
            for t, k, name, asset in ev:
                marks[t].append((s, k, name, asset))
        for s, ev in sorted(changes.items()):
            for t in ev:
                marks[t].append((s, "event"))
        for s, ev in sorted(getattr(changes, "swaps", {}).items()):
            for t in ev:
                marks[t].append((s, "issuer"))
        dated = {
            d: hashlib.sha256(repr(v).encode()).hexdigest() for d, v in marks.items()
        }

        # Compare unordered sets of typed bars per session, not file mtimes: providers
        # routinely rewrite entire Parquet partitions for a single new close.
        def signatures(raw):
            return {
                str(d): [n, str(a), str(b)]
                for d, n, a, b in source.execute(
                    """
            select trade_date,count(*),sum(h),bit_xor(h) from
            (select trade_date,hash(symbol,open,high,low,close,volume) h
             from read_parquet(?) where adjustment=? and trade_date<=?)
             group by 1 order by 1""",
                    [
                        [str(p) for p in index.bar_paths(folder, raw)],
                        "raw" if raw else "all",
                        clock[-1],
                    ],
                ).fetchall()
            }

        bars = signatures(False)
        raw_bars = signatures(True)
        corporate = {
            str(d): [n, str(a), str(b)]
            for d, n, a, b in source.execute(
                """
          select d,count(*),sum(h),bit_xor(h) from (
              select greatest(coalesce(ex_date,effective_date,process_date),process_date) d,
                hash(action_id,symbol,related_symbol,action_type,process_date,ex_date,effective_date,
                     payable_date,rate,old_rate,new_rate,cash_rate,special,raw_json) h
              from read_parquet(?)) where d<=? group by d order by d""",
                [
                    str(folder / "corporate_actions/corporate_actions.parquet"),
                    clock[-1],
                ],
            ).fetchall()
        }
    if index.revision(folder) != raw:
        raise ValueError("核对期间行情发生变化，请重试")
    return {
        "raw": raw,
        "clock": clock,
        "bars": bars,
        "raw_bars": raw_bars,
        "corporate": corporate,
        "dated": dated,
        "evidence": evidence,
        "changes": changes,
        "pipeline": pipeline(),
        "folder": str(folder.resolve()),
    }


def metadata(file):
    with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return {
            k: json.loads(v) for k, v in db.execute("select key,value from metadata")
        }


def clone(old, dest):
    if dest.exists():
        raise FileExistsError(dest)
    if sys.platform == "darwin":
        result = subprocess.run(
            ["/bin/cp", "-c", str(old), str(dest)], capture_output=True, check=False
        )
        if result.returncode == 0:
            return
        dest.unlink(missing_ok=True)
    shutil.copyfile(old, dest)


def delta(inputs, previous, market, first, last):
    """Earliest session requiring recomputation, or None if only manifests changed."""
    if (
        not previous
        or previous.get("pipeline") != inputs["pipeline"]
        or previous["source"] != inputs["folder"]
    ):
        return first
    changed = []
    for key in ("raw_bars", "dated", "corporate") if market else ("bars",):
        left = previous.get("prefix", {}).get(key, {})
        right = inputs[key]
        changed.extend(
            d
            for d in set(left) | set(right)
            if d <= last and left.get(d) != right.get(d)
        )
    changed.extend(
        set(previous.get("prefix", {}).get("clock", []))
        ^ {d for d in inputs["clock"] if d <= last}
    )
    if changed:
        return max(first, min(changed))
    return next((d for d in inputs["clock"] if d > last), None)


def append(db, part, reference):
    """Stitch a chronology. Preserve pre-roll for symbols first identified in a later year."""
    db.execute("attach database ? as other", (part.resolve().as_uri() + "?mode=ro",))
    try:
        current = {
            k: json.loads(v)
            for k, v in db.execute("select key,value from other.metadata")
        }
        for k in [
            "prices_manifest",
            "revision",
            "weights",
            "featureVersion",
            "schema",
            "priceAdjustment",
            "source",
            "market",
        ]:
            if current[k] != reference[k]:
                raise ValueError("分区来源不一致 " + k)
        prev = db.execute("select max(day) from main.sessions").fetchone()[0]
        early = db.execute("select min(day) from other.sessions").fetchone()[0]
        if prev and prev >= early:
            raise ValueError("检测到日期重叠，已停止合并")
        with db:
            db.execute("insert into main.sessions select * from other.sessions")
            db.execute("insert or replace into main.names select * from other.names")
            db.execute("insert into main.signals select * from other.signals")
            db.execute("insert or ignore into main.prices select * from other.prices")
            if current["priceAdjustment"] == "asof_raw":
                for table in ("adjustments", "discontinuities"):
                    db.execute(
                        f"insert or ignore into main.{table} select * from other.{table}"
                    )
    finally:
        db.execute("detach database other")


def index_rounds(db, first):
    """Recount first signals only over eligible rows, including the three-day boundary."""
    db.execute(
        "create index if not exists signal_days on signals(day,symbol) where v18_signal=1 or v19_signal=1"
    )
    dates = [r[0] for r in db.execute("select day from sessions order by day")]
    slots = {d: i for i, d in enumerate(dates)}
    start = next(i for i, d in enumerate(dates) if d >= first)
    lookback = dates[max(0, start - 3)]
    seen = ({}, {})
    edits = []
    for d, s, a, b, u, v in db.execute(
        """select day,symbol,v18_signal,v19_signal,v18_first,v19_first
        from signals indexed by signal_days where day>=? and (v18_signal=1 or v19_signal=1)
        order by day,symbol""",
        (lookback,),
    ):
        n = slots[d]
        flags = []
        for val, history in zip((a, b), seen):
            flags.append(int(val and n - history.get(s, -10) > 3))
            if val:
                history[s] = n
        if n >= start and flags != [u, v]:
            edits.append((*flags, d, s))
    db.executemany(
        "update signals set v18_first=?,v19_first=? where day=? and symbol=?", edits
    )
    db.execute(
        "create index if not exists round_days on signals(day,symbol) where v18_first=1 or v19_first=1"
    )
    return len(edits)


def dated_names(db, inputs):
    db.execute("""create table if not exists dated_names(
        symbol text,known text,company text,primary key(symbol,known)) without rowid""")
    db.execute("delete from dated_names")
    db.executemany(
        "insert or replace into dated_names values(?,?,?)",
        (
            (s, d, n)
            for s, items in inputs["evidence"].items()
            for d, k, n, sid in items
            if k in index.NORMAL
        ),
    )
    db.execute(
        "create table if not exists boundaries(symbol text,day text,primary key(symbol,day)) without rowid"
    )
    db.execute("delete from boundaries")
    db.executemany(
        "insert or ignore into boundaries values(?,?)",
        ((s, d) for s, dates in inputs["changes"].items() for d in dates),
    )
    db.executemany(
        "insert or ignore into boundaries values(?,?)",
        (
            (s, d)
            for s, dates in getattr(inputs["changes"], "swaps", {}).items()
            for d in dates
        ),
    )


def catalog(db):
    start, end, days, count = db.execute(
        "select min(day),max(day),count(*),sum(scanned) from sessions"
    ).fetchone()
    if not count:
        raise ValueError("空的信号库")
    v18, v19, both = (
        db.execute("""select coalesce(sum(v18_first),0),coalesce(sum(v19_first),0),
        coalesce(sum(v18_first and v19_first),0) from signals indexed by round_days
        where v18_first=1 or v19_first=1""").fetchone()
    )
    symbols = [
        s
        for (s,) in db.execute(
            "select distinct symbol from signals indexed by by_symbol order by symbol"
        )
    ]
    return {
        "start": start,
        "end": end,
        "days": days,
        "rows": count,
        "v18": v18,
        "v19": v19,
        "both": both,
        "symbols": symbols,
    }


def finish(dest, inputs, market, progress, changed):
    from . import collisions

    folder = Path(inputs["folder"])
    with closing(sqlite3.connect(dest, uri=True)) as db:
        db.execute("pragma cache_size=-98304")
        first, last = db.execute("select min(day),max(day) from sessions").fetchone()
        days = [d for (d,) in db.execute("select day from sessions order by day")]
        if days != [d for d in inputs["clock"] if first <= d <= last]:
            raise ValueError("信号库存在交易日缺口")
        if market:
            if changed:
                progress("隔离行情与身份冲突", 0, 1)
                collisions.isolate(folder, db, changed, last, progress, raw=True)
                db.commit()
            with db:
                dated_names(db, inputs)
        progress("核对模型轮次", 0, 1)
        with db:
            if changed:
                index_rounds(db, changed)
            stats = catalog(db)
            if (
                stats["rows"]
                != db.execute("select count(*) from signals").fetchone()[0]
            ):
                raise ValueError("信号行数不匹配")
            if (
                market
                and db.execute(
                    "select 1 from signals where known is null or known>=day limit 1"
                ).fetchone()
            ):
                raise ValueError("发现非当日可知身份")
            collisions_n = (
                db.execute("select count(*) from collisions").fetchone()[0]
                if market
                else 0
            )
            revision = hashlib.sha256(
                (
                    inputs["raw"] + inputs["pipeline"] + first + last + str(market)
                ).encode()
            ).hexdigest()
            patch = {
                "prices_manifest": index.prices_manifest(folder),
                "revision": revision,
                "inputRevision": inputs["raw"],
                "pipeline": inputs["pipeline"],
                "prefix": {
                    k: inputs[k]
                    for k in (
                        ("raw_bars", "corporate", "clock", "dated")
                        if market
                        else ("bars", "clock")
                    )
                },
                "created": index.dt.datetime.now(index.dt.timezone.utc).isoformat(),
                "lab_catalog": stats,
                "quarantined": collisions_n,
            }
            db.executemany(
                "insert or replace into metadata values(?,?)",
                [
                    (k, json.dumps(v, ensure_ascii=False, separators=(",", ":")))
                    for k, v in patch.items()
                ],
            )
        progress("检查信号完整性", 1, 1)
        if db.execute("pragma quick_check").fetchone()[0] != "ok":
            raise ValueError("快照完整性检查失败")
    if index.revision(folder) != inputs["raw"] or pipeline() != inputs["pipeline"]:
        raise ValueError("校验时行情或模型已变动，请重新更新")
    return {k: v for k, v in stats.items() if k != "symbols"} | {
        "quarantined": collisions_n,
        "companies": len(stats["symbols"]),
    }


def assemble(parts, dest, inputs, market, progress):
    """Install precomputed partitions after verifying their provenance."""
    if dest.exists():
        raise FileExistsError(dest)
    reference = metadata(parts[0])
    if reference["revision"] != inputs["raw"] or reference["market"] != market:
        raise ValueError("初始分区已失效")
    clone(parts[0], dest)
    with closing(sqlite3.connect(dest, uri=True)) as db:
        db.execute("pragma cache_size=-131072")
        for i, part in enumerate(parts[1:], 1):
            progress("合并 " + part.name, i, len(parts))
            append(db, part, reference)
        first = db.execute("select min(day) from sessions").fetchone()[0]
    return finish(dest, inputs, market, progress, first)


def build(old, dest, inputs, market, first, progress):
    """Stream year-sized partitions even when the complete history needs rebuilding."""
    source = Path(inputs["folder"])
    last = inputs["clock"][-1]
    meta = metadata(old) if old.is_file() else {}
    current = meta.get("lab_catalog", {}).get("end", last)
    changed = delta(inputs, meta, market, first, current)
    if meta and (not changed or changed > first):
        clone(old, dest)
        if changed and changed <= current:
            progress("修订历史 · " + changed, 0, 1)
            with closing(sqlite3.connect(dest)) as db, db:
                for table in ("signals", "sessions", "prices") + (
                    ("collisions",) if market else ()
                ):
                    db.execute(f"delete from {table} where day>=?", (changed,))
                if market:
                    for table in ("adjustments", "discontinuities"):
                        db.execute(f"delete from {table} where known>=?", (changed,))
    if changed:
        changed = next((d for d in inputs["clock"] if d >= changed), None)
    if changed:
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix="slice-") as work:
            for year in range(int(changed[:4]), int(last[:4]) + 1):
                lo = max(changed, f"{year}-01-01")
                hi = min(last, f"{year}-12-31")
                if not any(lo <= d <= hi for d in inputs["clock"]):
                    continue
                dst = Path(work) / "part.sqlite"
                index.generate(source, dst, market, lo, hi, progress)
                expected = metadata(dst)
                if expected["revision"] != inputs["raw"]:
                    raise ValueError("构建期间行情变化")
                if not dest.is_file():
                    dst.rename(dest)
                else:
                    with closing(sqlite3.connect(dest, uri=True)) as db:
                        db.execute("pragma cache_size=-98304")
                        append(db, dst, expected)
                    dst.unlink()
    return finish(dest, inputs, market, progress, changed)
