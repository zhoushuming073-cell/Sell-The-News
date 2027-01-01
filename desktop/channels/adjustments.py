"""As-of multipliers for raw market histories.

Use ex_date for the price break and process_date for the earliest usable
business record. The supplied archive is a later bulk download, not an
announcement-time or revision-time database. Never read a vendor-adjusted bar.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path

import duckdb

Factor = tuple[float, float]
CASH = "cash_dividend"
STOCK = "stock_dividend"
SPLITS = {"forward_split", "reverse_split"}
UNKNOWN = {"spin_off": "分拆对价不明", "rights_distribution": "配股对价不明"}


class EventMap(dict[str, dict[str, Factor]]):
    """All factors are incremental and multiply bars strictly BEFORE ex.

    self[s][ex] is available on ex. late[s][known][ex] becomes available
    only on known, and multiplies (rather than replaces) earlier factors.
    blocked[s][known] means reset the usable history as of that day.
    """

    def __init__(self):
        super().__init__()
        self.late: dict[str, dict[str, dict[str, Factor]]] = {}
        self.blocked: dict[str, dict[str, str]] = {}
        self.stats: Counter[str] = Counter()


def _positive(value):
    return value is not None and math.isfinite(value) and value > 0


def _clock(db, folder, days):
    calendar = folder / "calendar/us_trading_calendar.parquet"
    if not calendar.is_file():
        raise ValueError("时点复权需要公司行动和交易日历")
    db.execute(
        """CREATE TEMP TABLE clock AS
           SELECT d,lag(d) OVER(ORDER BY d) AS prior
           FROM (SELECT trade_date::DATE d FROM read_parquet(?) WHERE trade_date::DATE<=?::DATE)""",
        [str(calendar), days[-1]],
    )
    clock = [
        d for (d,) in db.execute("SELECT d::VARCHAR FROM clock ORDER BY d").fetchall()
    ]
    offset = bisect_left(clock, days[0])
    if clock[offset:] != days or len(clock) != len(set(clock)):
        raise ValueError("时点复权必须使用连续、不重复的交易日")
    previous = (
        clock[offset - 1]
        if offset
        else (date.fromisoformat(days[0]) - timedelta(days=1)).isoformat()
    )
    return clock, previous


def _read(db, folder, days, previous):
    """Read whole effective-date groups with an arrival inside the window."""
    actions = folder / "corporate_actions/corporate_actions.parquet"
    if not actions.is_file():
        raise ValueError("时点复权需要公司行动和交易日历")
    # Earlier legs of a new payment or conflict must be replayed. Filtering
    # individual rows by ex or by process date loses one side of that pair.
    # Exclude future information before testing visibility for the group.
    db.execute(
        """CREATE TEMP TABLE actions AS
           SELECT DISTINCT symbol,ex_date::DATE AS ex,process_date::DATE AS stamp,
                  action_type AS kind,action_id,rate,old_rate,new_rate,special
           FROM read_parquet(?)
           WHERE action_type IN ('cash_dividend','forward_split','reverse_split',
                                 'stock_dividend','spin_off','rights_distribution')
             AND ex_date::DATE<=?::DATE AND process_date::DATE<=?::DATE AND symbol IS NOT NULL
           QUALIFY max(greatest(ex_date::DATE,process_date::DATE))
                   OVER(PARTITION BY symbol,ex_date)>?::DATE""",
        [str(actions), days[-1], days[-1], previous],
    )
    # Late cash can require a previous close in an older annual partition.
    # Inspect only those years containing an actual ex-date's previous close.
    years = db.execute("""SELECT DISTINCT year(prior) FROM clock JOIN actions ON ex=d
                          WHERE kind='cash_dividend' AND prior IS NOT NULL""").fetchall()
    files = [
        str(p)
        for year in sorted({y for (y,) in years} | {int(days[-1][:4])})
        for p in sorted(
            (folder / "daily_bars_raw" / ("year=" + str(year))).glob("data_*.parquet")
        )
    ]
    if not files:
        raise ValueError("缺少未复权日线，无法核对公司行动")
    # Aggregate only the small set of prices required for cash adjustments.
    # No forward fill across suspensions, no VWAP or adjusted-close fallback.
    db.execute(
        """CREATE TEMP TABLE closes AS
           WITH wanted AS (
              SELECT DISTINCT a.symbol,c.prior,a.ex FROM actions a JOIN clock c ON a.ex=c.d
              WHERE a.kind='cash_dividend'
           )
           SELECT p.symbol,w.ex,CASE WHEN count(*)=1 AND max(p.volume)>0
                    AND max(p.low)>0 AND max(p.low)<=max(p.close) AND max(p.close)<=max(p.high)
                    THEN max(p.close) END AS px
           FROM read_parquet(?) p JOIN wanted w ON p.symbol=w.symbol AND p.trade_date::DATE=w.prior
           WHERE p.trade_date<=?::DATE AND p.adjustment='raw'
           GROUP BY p.symbol,w.ex""",
        [files, days[-1]],
    )
    cursor = db.execute(
        """SELECT a.symbol,a.ex::VARCHAR,greatest(a.ex,a.stamp)::VARCHAR,a.kind,
                  a.action_id,a.rate,a.old_rate,a.new_rate,a.special,c.px
           FROM actions a LEFT JOIN closes c USING(symbol,ex)
           ORDER BY a.symbol,a.ex,greatest(a.ex,a.stamp),a.kind,a.action_id"""
    )
    while rows := cursor.fetchmany(8192):
        yield from rows


def _factor(rows):
    """Cumulative factor for one ex-date from records known so far."""
    cash = {}
    shares = None
    ids = set()
    for _, _, _, kind, key, rate, old, new, special, prev in rows:
        if key is not None and key in ids:
            return "同一公司行动存在冲突版本"
        ids.add(key)
        if kind in UNKNOWN:
            return UNKNOWN[kind]
        if kind == CASH:
            if not _positive(prev):
                return "除息前一交易日无有效原始收盘价"
            if not _positive(rate):
                return "现金分红无效"
            if (rate, special) in cash:
                return "同额现金分红重复，需核实"
            cash[rate, special] = rate
            continue
        if kind in SPLITS:
            if not (_positive(new) and _positive(old)):
                return "拆合股比例无效"
            ratio = new / old
            if (
                not _positive(ratio)
                or (kind == "forward_split" and ratio <= 1)
                or (kind == "reverse_split" and ratio >= 1)
            ):
                return "拆合股比例与方向不符"
        else:
            # The archive stores 5% stock dividends as rate=1.05.
            if kind != STOCK or not _positive(rate) or rate <= 1:
                return "送股比例不明"
            ratio = rate
        if shares is not None and not math.isclose(shares, ratio, rel_tol=1e-10):
            return "同日股数调整存在冲突"
        # One stock distribution may be described as both split and dividend.
        if shares is None:
            shares = ratio
    if cash and shares is not None:
        return "现金分红和股数调整同日，单位不明"
    if shares is not None:
        return (1 / shares, shares) if _positive(1 / shares) else "股数倍率越界"
    total = math.fsum(cash.values())
    if total >= prev:
        return "现金分红不低于前收"
    return ((prev - total) / prev, 1.0)


def events(folder: Path, days: list[str]) -> EventMap:
    """Return on-time, delayed and ambiguous adjustments for a date interval."""
    result = EventMap()
    if not days:
        return result
    with closing(
        duckdb.connect(
            config={
                "threads": 1,
                "memory_limit": "512MB",
                "temp_directory": "",
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            }
        )
    ) as db:
        clock, previous = _clock(db, Path(folder), days)
        available = set(clock)
        stream = _read(db, Path(folder), days, previous)
        for (s, ex), by_ex in groupby(stream, key=lambda r: (r[0], r[1])):
            observed = []
            prior = (1.0, 1.0)
            for stamp, batch in groupby(by_ex, key=lambda r: r[2]):
                known = clock[bisect_left(clock, stamp)]
                for row in batch:
                    observed.append(row)
                    if known >= days[0]:
                        result.stats[row[3]] += 1
                value = _factor(observed) if ex in available else "除权日不是交易日"
                # A delayed split can describe the old ticker's final trading
                # day rather than the first day at the new share count. The
                # archive cannot resolve which bars to adjust (e.g. CRIS).
                # Never infer the split date from later prices.
                if (
                    known != ex
                    and any(r[3] in SPLITS for r in observed)
                    and value != prior
                ):
                    value = "拆合股迟报，实际换股日不明"
                if isinstance(value, str):
                    if known >= days[0]:
                        result.blocked.setdefault(s, {})[known] = value
                        result.stats["blocked"] += 1
                    break
                # All local bars are already on the new share basis. Preserve
                # the old factor only for disambiguating a subsequent record.
                if ex < days[0]:
                    prior = value
                    continue
                if value == prior:
                    result.stats["redundant"] += 1
                    continue
                delta = value[0] / prior[0], value[1] / prior[1]
                if known == ex:
                    result.setdefault(s, {})[ex] = delta
                    result.stats["on_time"] += 1
                else:
                    late = result.late.setdefault(s, {}).setdefault(known, {})
                    old = late.get(ex, (1.0, 1.0))
                    late[ex] = (old[0] * delta[0], old[1] * delta[1])
                    result.stats["late"] += 1
                prior = value
    return result
