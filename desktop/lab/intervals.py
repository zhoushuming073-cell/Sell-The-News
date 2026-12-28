"""Read published five-minute partitions. No catalogue connection or source writes."""

import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import _duckdb as sql

sys.path.insert(0, str(Path(__file__).resolve().parent))
from identity import version

FORMAT = "%Y-%m-%dT%H:%M"
# Only complete intervals. Local time is always exchange time, independent of macOS settings.
VALID = """session in ('pre','regular','post') and session_minute>=0
    and session_minute%5=0 and session_minute+5<=session_length
    and volume>=0 and trade_count>=0 and isfinite(open+high+low+close)
    and low>0 and low<=least(open,close) and high>=greatest(open,close)"""


def symbol_buckets(db, symbols):
    return {
        str(n)
        for (n,) in db.execute(
            "select distinct md5_number_lower(unnest(?))%32", [symbols]
        ).fetchall()
    }


def select_files(db, paths, symbols):
    buckets = symbol_buckets(db, symbols)
    return [p for p in paths if Path(p).parent.name[7:] in buckets]


def coverage(db, paths):
    if not paths:
        return None
    first, last, count, n = db.execute(
        """
        select min(stats_min_value),max(stats_max_value),sum(num_values),count(distinct file_name)
        from parquet_metadata(?) where path_in_schema='trade_date'""",
        [paths],
    ).fetchone()
    if n != len(paths) or not first or not last:
        raise ValueError("5 分钟分区元数据不完整，请刷新")
    return dict(first=first, last=last, rows=int(count), parts=n)


def fetch_page(db, paths, req):
    width = int(req["width"])
    if width not in (5, 15, 30, 60):
        raise ValueError("无效分钟周期")
    limit = min(1024, max(1, int(req.get("limit", 300))))
    edge = datetime.strptime(req["until"], FORMAT)
    before = datetime.strptime(req["before"], FORMAT) if req.get("before") else None
    direction = req.get("step", 0)
    forward = direction == 1
    if direction:
        limit = 1
    op = ">" if forward else "<" if direction else "<="
    order = "asc" if forward else "desc"
    session = "" if req.get("extended") else "and session='regular'"
    symbol = req["symbol"]
    files = select_files(db, paths, [symbol])
    # Seek one bucket and one year at a time. Do not scan 25 GB to pan a chart.
    years = sorted(files, reverse=not forward)
    rows = []
    for path in years:
        year = int(Path(path).parent.parent.name[5:])
        if (forward and year < edge.year) or (
            not forward and year > (before or edge).year
        ):
            continue
        query = f"""
        with src as (
            select *, timezone('America/New_York',ts_utc) as et,
                session_minute%{width} as offset_min
            from read_parquet(?,hive_partitioning=false)
            where symbol=? and {VALID} {session}
        ), bins as (
            select *,et-offset_min*interval 1 minute as started,
              least({width},session_length-session_minute+offset_min) as duration
            from src where et::date=trade_date
        ), agg as (
            select started, started+duration*interval 1 minute as finished,
              arg_min(open,ts_utc),max(high),min(low),arg_max(close,ts_utc),
              sum(volume),count(*),session,sum(trade_count),
              case when countif(volume>0 and (vwap is null or not isfinite(vwap)))=0
                then sum(volume*vwap)/nullif(sum(volume),0) end, count(distinct ts_utc)
            from bins group by started,session,duration
        )
        select * from agg where finished {op} ? and started < ?
          order by started {order} limit {limit - len(rows)}"""
        rows.extend(
            db.execute(
                query, [path, symbol, edge, before or datetime(9999, 1, 1)]
            ).fetchall()
        )
        if len(rows) >= limit:
            break
    result = []
    for start, end, o, h, l, c, v, n, kind, trades, vwap, unique in reversed(rows):
        if n != unique or (result and result[-1]["time"] >= start.strftime(FORMAT)):
            raise ValueError("5 分钟时间重复，请核对数据后刷新")
        result.append(
            dict(
                time=start.strftime(FORMAT),
                finish=end.strftime(FORMAT),
                session=kind,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=v,
                days=1,
                observed=n,
                expected=int((end - start).total_seconds() / 300),
                trades=trades,
                vwap=vwap,
            )
        )
    return result


def query(req):
    paths = req["files"]
    stamp = version(paths)
    db = sql.connect(
        ":memory:",
        config=dict(
            threads=3,
            memory_limit="768MB",
            temp_directory="",
            autoload_known_extensions=False,
            autoinstall_known_extensions=False,
        ),
    )
    if req.get("catalog"):
        result = coverage(db, paths)
        if result:
            result["stamp"] = stamp
    else:
        if req.get("stamp", stamp) != stamp:
            raise ValueError("分区已更新，请刷新以避免混用新旧行情")
        if not paths:
            raise ValueError("当前行情目录没有已发布的 5 分钟分区")
        result = fetch_page(db, paths, req)
    if stamp != version(paths):
        raise ValueError("分钟分区已更新，请刷新")
    return result


def job_files(paths, config):
    with sql.connect(":memory:") as db:
        buckets = symbol_buckets(db, config["symbols"])
        selected = [p for p in paths if Path(p).parent.name[7:] in buckets]
    by_year = range(int(config["start"][:4]), int(config["end"][:4]) + 1)
    chosen = [p for p in selected if int(Path(p).parent.parent.name[5:]) in by_year]
    if not chosen or len(chosen) != len(by_year) * len(buckets):
        raise ValueError("5 分钟分区未覆盖回测年份或股票池")
    return chosen


class MinuteBar(NamedTuple):
    time: str
    finish: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    trades: int
    vwap: float | None


def batches(db, paths, cfg):
    # One sorted year per cursor. Never expose the cursor or pending rows to Context.
    for year in sorted({Path(p).parent.parent.name for p in paths}):
        parts = [p for p in paths if Path(p).parent.parent.name == year]
        cur = db.execute(
            f"""
            select trade_date,symbol,timezone('America/New_York',ts_utc) as et,
            session_minute,session_length,open,high,low,close,volume,trade_count,
            case when isfinite(vwap) then vwap end
            from read_parquet(?,hive_partitioning=false)
            where trade_date between ?::DATE and ?::DATE and session='regular'
                and symbol in (select unnest(?)) and {VALID}
            order by trade_date,symbol,ts_utc""",
            [parts, cfg["start"], cfg["end"], cfg["symbols"]],
        )
        while chunk := cur.fetchmany(4096):
            yield from chunk


class MinuteFeed:
    def __init__(self, feed):
        self.feed = feed
        self.cursor = feed.db.cursor()
        self.rows = batches(self.cursor, feed.files["minutes"], feed.cfg)
        self.next = next(self.rows, None)
        if not self.next:
            raise ValueError("股票池和区间没有常规时段分钟数据")
        feed.audit.update(minuteBars=0, minuteGaps=0)
        feed.warnings.add(
            "5 分钟线仅用于收盘研究，常规时段未复权，订单仍按 LEAN 日线成交"
        )

    def at_close(self, clock):
        day = clock.date()
        data = defaultdict(list)
        audit = self.feed.audit
        while self.next and self.next[0] <= day:
            d, s, t, offset, length, *values = self.next
            end = t + timedelta(minutes=5)
            if (
                d != day
                or t
                != datetime.combine(day, datetime.min.time())
                + timedelta(minutes=570 + offset)
                or end > clock
            ):
                raise ValueError(f"分钟交易时点与 LEAN 不一致 {s} {t} / {clock}")
            series = data[s]
            if series and series[-1].time >= t.strftime(FORMAT):
                raise ValueError(f"分钟数据重复 {s} {t}")
            series.append(MinuteBar(t.strftime(FORMAT), end.strftime(FORMAT), *values))
            audit["minuteBars"] += 1
            self.next = next(self.rows, None)
        n = (clock.hour * 60 + clock.minute - 570) // 5
        for s in self.feed.cfg["symbols"]:
            if len(data[s]) != n:
                audit["minuteGaps"] += 1
                self.feed.warnings.add(
                    "常规时段有分钟缺口，未填补。请检查 minuteGaps 和策略过滤条件"
                )
        return {s: tuple(rows) for s, rows in data.items()}


if __name__ == "__main__":
    try:
        print(json.dumps(query(json.load(sys.stdin)), allow_nan=False))
    except Exception as e:
        sys.exit("5 分钟行情读取失败 · " + str(e)[:300])
