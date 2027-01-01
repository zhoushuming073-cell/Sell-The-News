"""Quarantine possible ticker aliases using only trailing quotes and today's pool.

The vendor can publish the same issuer's bars under an old and a future
symbol. A repeated match between admitted listings is ambiguous, so neither
ticker is tradable that day. No issuer is chosen using later events or scores.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

import duckdb

WINDOW = 5
CHUNK = 50
SCHEMA = """
CREATE TABLE IF NOT EXISTS collisions(
    day TEXT NOT NULL, symbol TEXT NOT NULL, asset_id TEXT NOT NULL, known TEXT,
    peers TEXT NOT NULL, window_start TEXT NOT NULL, ohlcv TEXT NOT NULL,
    reason TEXT NOT NULL, n_bars INTEGER NOT NULL,
    PRIMARY KEY(day,symbol)
) WITHOUT ROWID
"""
# Exact equality on all five vendor fields. In particular a matching close,
# sparse trading, similar returns or split-proportional quotes are not enough.
DUPLICATES = """
SELECT trade_date::DATE::VARCHAR,open,high,low,close,volume,list(symbol)
FROM read_parquet(?)
WHERE adjustment=? AND trade_date BETWEEN ?::DATE AND ?::DATE
  AND volume>0 AND low>0 AND high>=greatest(open,close) AND low<=least(open,close)
  AND isfinite(open) AND isfinite(high) AND isfinite(low) AND isfinite(close)
  AND isfinite(volume) AND symbol IS NOT NULL
GROUP BY 1,2,3,4,5,6 HAVING count(*)>1
"""


def _quotes(reader, folder, calendar, mode):
    """Yield even empty days, breaking a match across any trading-day gap."""
    for n in range(0, len(calendar), CHUNK):
        days = calendar[n : n + CHUNK]
        parts = []
        for year in sorted({d[:4] for d in days}):
            paths = sorted(
                (folder / ("daily_bars_" + mode) / ("year=" + year)).glob(
                    "data_*.parquet"
                )
            )
            if not paths:
                raise ValueError(f"{year} 年缺少日线，无法核验重复行情")
            parts.extend(str(p) for p in paths)
        rows = reader.execute(DUPLICATES, [parts, mode, days[0], days[-1]]).fetchall()
        matches = defaultdict(list)
        for d, o, h, l, c, v, symbols in rows:
            syms = set(symbols)
            if len(syms) > 1:
                matches[d].append(
                    ((float(o), float(h), float(l), float(c), int(v)), syms)
                )
        for d in days:
            yield d, matches[d]


def _groups(reader, folder, calendar, mode):
    # Only retain symbols with a duplicate quote on every day. Grouping by
    # the whole sequence also prevents changing partners from forming a pair.
    dates = deque(maxlen=WINDOW)
    prior = {}
    for d, matches in _quotes(reader, folder, calendar, mode):
        dates.append(d)
        current = {}
        groups = defaultdict(list)
        for bar, symbols in matches:
            for s in symbols:
                seq = prior.get(s, ())[-(WINDOW - 1) :] + (bar,)
                current[s] = seq
                if len(seq) == WINDOW:
                    groups[seq].append(s)
        prior = current
        confirmed = []
        for seq, tickers in groups.items():
            if (
                len(tickers) < 2
                or len(set(seq)) == 1
                or not any(q[1] > q[2] for q in seq)
            ):
                continue
            evidence = [[day, *values] for day, values in zip(dates, seq, strict=True)]
            confirmed.append((sorted(tickers), evidence))
        yield d, confirmed


def _isolate_day(db, d, groups, affected):
    records = []
    missing = matches = 0
    for tickers, window in groups:
        # A backfilled alias that is NOT in this day's admissible universe
        # cannot result in two positions. Leave the sole eligible name intact.
        members = {}
        for s in tickers:
            row = db.execute(
                "SELECT asset_id,known,n_bars FROM signals WHERE day=? AND symbol=?",
                (d, s),
            ).fetchone()
            if row is not None:
                members[s] = tuple(row)
        if len(members) < 2:
            continue
        matches += 1
        evidence = json.dumps(window, allow_nan=False, separators=(",", ":"))
        for s, (asset, known, count) in members.items():
            peers = json.dumps([p for p in members if p != s], separators=(",", ":"))
            records.append(
                (
                    d,
                    s,
                    asset,
                    known,
                    peers,
                    window[0][0],
                    evidence,
                    "same_ohlcv_5d",
                    count,
                )
            )
            missing += int(count < 60)
            affected.add(s)
    if not records:
        return 0, 0, 0
    db.executemany("INSERT INTO collisions VALUES(?,?,?,?,?,?,?,?,?)", records)
    db.executemany(
        "DELETE FROM signals WHERE day=? AND symbol=?", (r[:2] for r in records)
    )
    n = len(records)
    changed = db.execute(
        """UPDATE sessions SET scanned=scanned-?,missing=missing-?,unmatched=unmatched+?
        WHERE day=? AND scanned>=? AND missing>=?""",
        (n, missing, n, d, n, missing),
    )
    if changed.rowcount != 1:
        raise ValueError(f"{d} 证券计数与信号冲突，已停止隔离")
    return n, missing, matches


def isolate(
    folder: Path,
    db: sqlite3.Connection,
    first: str,
    last: str,
    progress,
    *,
    raw: bool = False,
) -> dict:
    """Process a range of a *staged dynamic* archive before episode re-ranking.

    Returns newly removed rows, groups (one per quote sequence and day),
    distinct symbols, affected days, and removed insufficient-history rows.
    The caller must recompute both *_first flags after successful isolation.
    A savepoint preserves the caller's surrounding transaction, if any.
    """
    folder = Path(folder)
    if date.fromisoformat(first) > date.fromisoformat(last):
        raise ValueError("重复行情核验日期顺序错误")
    targets = {
        d
        for (d,) in db.execute(
            "SELECT day FROM sessions WHERE day BETWEEN ? AND ?", (first, last)
        )
    }
    stats = {"removed": 0, "groups": 0, "symbols": 0, "days": 0, "insufficient": 0}
    affected = set()
    db.execute("SAVEPOINT channel_isolate")
    try:
        db.execute(SCHEMA)
        if targets:
            with duckdb.connect(
                config={
                    "threads": 1,
                    "memory_limit": "512MB",
                    "temp_directory": "",
                    "autoinstall_known_extensions": False,
                    "autoload_known_extensions": False,
                }
            ) as reader:
                days = [
                    d
                    for (d,) in reader.execute(
                        """SELECT trade_date::DATE::VARCHAR FROM read_parquet(?)
                           WHERE trade_date::DATE<=?::DATE ORDER BY 1""",
                        [
                            str(folder / "calendar/us_trading_calendar.parquet"),
                            max(targets),
                        ],
                    ).fetchall()
                ]
                if len(days) != len(set(days)) or not targets.issubset(days):
                    raise ValueError("交易日历与信号库不一致，无法核验重复行情")
                # Include the preceding sessions even when this database starts
                # on Jan 1 or this is a one-session incremental update.
                calendar = days[max(0, days.index(min(targets)) - WINDOW + 1) :]
                total = len(targets)
                completed = 0
                progress("核验重复行情", 0, total)
                for d, groups in _groups(
                    reader, folder, calendar, "raw" if raw else "all"
                ):
                    if d not in targets:
                        continue
                    n, insufficient, matches = _isolate_day(db, d, groups, affected)
                    stats["removed"] += n
                    stats["groups"] += matches
                    stats["days"] += int(n > 0)
                    stats["insufficient"] += insufficient
                    completed += 1
                    if completed % 10 == 0 or completed == total:
                        progress("核验重复行情 · " + d, completed, total)
        stats["symbols"] = len(affected)
    except BaseException:
        db.execute("ROLLBACK TO channel_isolate")
        db.execute("RELEASE channel_isolate")
        raise
    db.execute("RELEASE channel_isolate")
    return stats
