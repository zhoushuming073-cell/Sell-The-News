"""Point-in-time US premarket and macro inputs for the research workbench."""

import datetime as dt
import json
import math
from pathlib import Path

from common import NY, encode, now, stamp, ticker

BENCHMARKS = ("SPY", "QQQ", "IWM")
# name, freshness in calendar days since period start, comparison
MACRO = {
    "VIXCLS": ("VIX 收盘", 7, "day"),
    "DGS10": ("10 年期美债", 7, "day"),
    "FEDFUNDS": ("联邦基金利率", 75, "month"),
    "CPIAUCSL": ("CPI", 90, "year"),
    "PCEPI": ("PCE 价格指数", 100, "year"),
    "UNRATE": ("失业率", 75, "month"),
    "GDP": ("名义 GDP", 210, "quarter"),
}


def _ny(t):
    return dt.datetime.fromisoformat(t).astimezone(NY)


def _timestamp(value):
    if not isinstance(value, str) or len(value) < 16:
        raise ValueError("请输入包含日期、时分的报价时间")
    try:
        return stamp(value)
    except (ValueError, OverflowError):
        raise ValueError("报价时间格式无效") from None


def _price(value):
    return type(value) in (int, float) and 1e-10 <= value <= 1e10


def save_quotes(store, quotes):
    """External adapter. Append only. Never backdate a manual observation."""
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 100:
        raise ValueError("每批需包含 1 至 100 条盘前报价")
    received = now()
    with store.db:
        for q in quotes:
            if not isinstance(q, dict) or not isinstance(q.get("symbol"), str):
                raise ValueError("缺少报价代码")  # noqa: TRY004 - public worker validation
            symbol = ticker(q["symbol"])
            source = q.get("source")
            if not isinstance(source, str) or not 1 <= len(source.strip()) <= 200:
                raise ValueError("请注明报价来源，最多 200 字")
            observed = _timestamp(q.get("observed"))
            published = _timestamp(q.get("available", observed))
            et = _ny(observed)
            if not observed <= published <= received:
                raise ValueError("来源可用时间应在观测时间与现在之间")
            if et.weekday() >= 5 or not dt.time(4) <= et.time() < dt.time(9, 30):
                raise ValueError("只接收纽约工作日 04:00 至 09:30 前的报价")
            for key in ("price", "previousClose"):
                value = q.get(key)
                if not _price(value):
                    raise ValueError("盘前价和前收盘价必须为有效正数")
            data = {
                "price": q["price"],
                "previousClose": q["previousClose"],
                "observed": observed,
                "published": published,
                "source": source.strip(),
            }
            store.put(
                "premarket",
                symbol,
                observed,
                str(et.date()),
                published,
                received,
                data["source"],
                encode(data),
                data,
            )
    return received


def _bars(db, paths, names, previous, day, clock):
    # Same bucket scheme as lab/intervals.py, without importing the LEAN runtime.
    buckets = {
        f"bucket={n}"
        for (n,) in db.execute(
            "SELECT DISTINCT md5_number_lower(unnest(?))%32", [names]
        ).fetchall()
    }
    years = {f"year={d.year}" for d in (previous, day)}
    parts = [
        p
        for p in paths
        if Path(p).parent.name in buckets and Path(p).parent.parent.name in years
    ]
    if not parts:
        return {}
    rows = db.execute(
        """
        WITH bars AS (
          SELECT symbol, trade_date, session, session_minute, session_length, close,
            timezone('America/New_York',ts_utc) AS et
          FROM read_parquet(?,hive_partitioning=false)
          WHERE symbol IN (SELECT unnest(?)) AND trade_date IN (?,?)
            AND session_minute>=0 AND session_minute%5=0
            AND session_minute+5<=session_length AND volume>=0 AND trade_count>=0
            AND isfinite(open+high+low+close) AND low>0
            AND low<=least(open,close) AND high>=greatest(open,close)
        )
        SELECT symbol,session,arg_max(close,et),max(et)+INTERVAL 5 MINUTE,
               count(*),count(DISTINCT et)
        FROM bars
        WHERE et+INTERVAL 5 MINUTE<=? AND (
          (trade_date=? AND session='regular' AND session_minute+5=session_length
            AND et=trade_date+INTERVAL 570 MINUTE+session_minute*INTERVAL 1 MINUTE)
          OR (trade_date=? AND session='pre' AND session_minute<330
            AND et=trade_date+INTERVAL 240 MINUTE+session_minute*INTERVAL 1 MINUTE)
        ) GROUP BY symbol,session
        """,
        [parts, names, previous, day, clock.replace(tzinfo=None), previous, day],
    ).fetchall()
    results = {}
    for symbol, session, price, end, count, distinct in rows:
        if distinct != count:
            raise ValueError("存在重复分钟线")
        row = results.setdefault(symbol, {"source": "本地未复权 5 分钟"})
        if session == "regular":
            row.update(previousClose=float(price), previousDate=str(previous))
        else:
            t = stamp(end.isoformat())
            row.update(price=float(price), observed=t, available=t, bars=count)
    return results


def _local(files, names, clock, issues):
    day = clock.date()
    if day.weekday() >= 5:
        return False, {}
    if not files.get("calendar"):
        issues.append("缺少交易日历，无法核实交易日和前收。")
        return None, {}
    import duckdb

    with duckdb.connect(
        config={
            "threads": 2,
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
        }
    ) as db:
        try:
            previous, valid, last = db.execute(
                """
                SELECT max(trade_date) FILTER (WHERE trade_date<?),
                  countif(trade_date=?), max(trade_date)
                FROM read_parquet(?)""",
                [day, day, files["calendar"]],
            ).fetchone()
        except duckdb.Error:
            issues.append("交易日历读取失败。")
            return None, {}
        if not valid:
            if last and previous and day <= last:
                return False, {}
            issues.append("交易日历未覆盖当日。")
            return None, {}
        if not previous or not files.get("minutes"):
            issues.append("缺少上一交易日或本地 5 分钟分区。")
            return True, {}
        try:
            return True, _bars(db, files["minutes"], names, previous, day, clock)
        except (duckdb.Error, ValueError, OSError):
            issues.append("本地 5 分钟分区读取失败或时间重复，已排除。")
            return True, {}


def _premarket(store, at, names, files, issues):
    clock = _ny(at)
    trading, local = _local(files, names, clock, issues)
    result = []
    for name in names:
        row = local.get(name, {})
        external = store.db.execute(
            """
            SELECT payload,available FROM records WHERE kind='premarket'
            AND symbol=? AND period=? AND available<=?
            ORDER BY ref DESC,available DESC,id DESC LIMIT 1
        """,
            (name, str(clock.date()), at),
        ).fetchone()
        if external:
            q = json.loads(external["payload"])
            if not row.get("previousClose") or q["observed"] >= row.get("observed", ""):
                row = dict(q, available=external["available"])
        result.append(dict(**row, symbol=name))
    return trading, result


def _macro(store, at):
    day = _ny(at).date()
    result = []
    for code, (_, _, period) in MACRO.items():
        # Resolve revisions per period before filtering null observations.
        rows = store.db.execute(
            """
            WITH versions AS (
              SELECT period,available,source,json_extract(payload,'$.value') AS value,
                row_number() OVER (PARTITION BY period ORDER BY available DESC,id DESC) AS n
              FROM records WHERE kind='macro' AND symbol=? AND available<=? AND period<=?
            ) SELECT * FROM versions WHERE n=1 AND value IS NOT NULL
              ORDER BY period DESC LIMIT 14
        """,
            (code, at, str(day)),
        ).fetchall()
        row = {"code": code}
        result.append(row)
        if not rows:
            continue
        latest = rows[0]
        d = dt.date.fromisoformat(latest["period"])
        value = latest["value"]
        row.update(
            value=value,
            date=str(d),
            available=latest["available"],
            source=latest["source"],
        )
        if period == "day":
            compare = next(
                (
                    r
                    for r in rows[1:]
                    if (d - dt.date.fromisoformat(r["period"])).days <= 7
                ),
                None,
            )
        else:
            months = {"month": 1, "year": 12, "quarter": 3}[period]
            y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
            compare = next(
                (r for r in rows if r["period"] == str(dt.date(y, m + 1, 1))), None
            )
        if compare and (period not in ("year", "quarter") or compare["value"] > 0):
            delta = (
                100 * (value / compare["value"] - 1)
                if period in ("year", "quarter")
                else value - compare["value"]
            )
            row.update(
                delta=delta,
                baseDate=compare["period"],
                available=max(latest["available"], compare["available"]),
            )
    return result


def _clip(n):
    return max(-1, min(1, n))


def inputs(store, symbol, at, files):
    """Reusable time-aligned observations. Does not mutate state or call providers."""
    at = _timestamp(at)
    names = list(dict.fromkeys((*BENCHMARKS, ticker(symbol))))
    issues = []
    trading, quotes = _premarket(store, at, names, files or {}, issues)
    return dict(
        **evaluate(at, quotes, _macro(store, at), trading_day=trading), issues=issues
    )


def evaluate(at, quotes=(), macro=(), *, trading_day):
    """Pure adapter for external snapshots. One observation per symbol or series."""
    at = _timestamp(at)
    clock = _ny(at)
    trading = False if clock.weekday() >= 5 else trading_day
    if trading is not None and type(trading) is not bool:
        raise ValueError("交易日标记应为 True、False 或 None")
    if trading is False:
        state = "休市"
    elif trading is None:
        state = "交易日待核实"
    elif clock.time() < dt.time(4):
        state = "盘前未开始"
    elif clock.time() < dt.time(9, 30):
        state = "盘前"
    else:
        state = "盘前已结束"
    by_symbol = {}
    for q in quotes:
        symbol = ticker(q["symbol"])
        if symbol in by_symbol:
            raise ValueError("每个代码只传一条盘前报价")
        status, change = "有效", None
        row = dict(q, symbol=symbol)
        if not row.get("observed"):
            status = "休市" if trading is False else "无盘前报价"
        else:
            observed = _timestamp(row["observed"])
            available = _timestamp(row["available"])
            et = _ny(observed)
            if not observed <= available <= at or et.date() != clock.date():
                continue
            row.update(observed=observed, available=available)
            if trading is False:
                status = "休市"
            elif not dt.time(4) <= et.time() <= dt.time(9, 30):
                status = "非盘前"
            elif not row.get("source") or not _price(row.get("price")):
                status = "来源或价格无效"
            elif not _price(row.get("previousClose")):
                status = "缺少前收"
            else:
                change = 100 * (row["price"] / row["previousClose"] - 1)
                if clock - et > dt.timedelta(minutes=15):
                    status = "超过 15 分钟"
                elif clock.time() >= dt.time(9, 30):
                    status = "盘前已结束"
                elif trading is None:
                    status = "交易日待核实"
        by_symbol[symbol] = dict(row, status=status, change=change)
    series = {}
    for m in macro:
        code = m["code"]
        if code not in MACRO or code in series:
            raise ValueError("只接受已定义且不重复的宏观序列")
        name, limit, _ = MACRO[code]
        if m.get("value") is None:
            series[code] = {"code": code, "name": name, "status": "未同步"}
            continue
        d = dt.date.fromisoformat(m["date"])
        available = _timestamp(m["available"])
        if available > at or d > clock.date():
            continue
        if not m.get("source") or any(
            type(v) not in (int, float) or not math.isfinite(v)
            for v in (m["value"], m.get("delta", 0))
        ):
            raise ValueError("宏观指标需要来源与有效数值")
        status = "过期" if (clock.date() - d).days > limit else "有效"
        series[code] = dict(m, name=name, available=available, status=status)
    snapshot = {
        "at": at,
        "session": state,
        "quotes": list(by_symbol.values()),
        "macro": list(series.values()),
    }
    return dict(**snapshot, factor=_score(snapshot), environment=_environment(series))


def _environment(series):
    def delta(code):
        item = series.get(code, {})
        return item.get("delta") if item.get("status") == "有效" else None

    labels = {}
    inflation = delta("PCEPI")
    if inflation is not None:
        inflation = round(inflation, 2)
        labels["PCE 同比"] = (
            "高于 2%" if inflation > 2 else "低于 2%" if inflation < 2 else "持平 2%"
        )
    for code, label in (("UNRATE", "失业率环比"), ("FEDFUNDS", "联邦基金利率环比")):
        change = delta(code)
        if change is not None:
            labels[label] = "上升" if change > 0 else "下降" if change < 0 else "持平"
    return labels


def _score(snapshot):
    parts = []
    for q in snapshot["quotes"]:
        if q["symbol"] in BENCHMARKS and q["status"] == "有效":
            parts.append((q["symbol"], _clip(q["change"] / 2), 0.2, q["available"]))
    for m in snapshot["macro"]:
        if m["status"] != "有效":
            continue
        if m["code"] == "VIXCLS":
            parts.append(("VIX", _clip((20 - m["value"]) / 10), 0.25, m["available"]))
        if m["code"] == "DGS10" and "delta" in m:
            parts.append(("美债", _clip(-m["delta"] / 0.15), 0.15, m["available"]))
    weight = sum(w for _, _, w, _ in parts)
    score = round(sum(s * w for _, s, w, _ in parts) / weight, 4) if weight else None
    label = (
        "数据不足"
        if score is None
        else "偏好风险"
        if score >= 0.25
        else "规避风险"
        if score <= -0.25
        else "中性"
    )
    return {
        "score": score,
        "confidence": round(weight, 2),
        "available": max((t for _, _, _, t in parts), default=None),
        "detail": label
        + (" · " + " / ".join(k for k, *_ in parts) if parts else " · 无有效市场指标"),
    }


def factor(store, symbol, at, files):
    return inputs(store, symbol, at, files)["factor"]


def run(store, p, at, files):
    symbol = ticker(p["symbol"])
    if "quotes" in p:
        if p.get("at"):
            raise ValueError("历史回放只读，请先返回最新时点")
        at = save_quotes(store, p["quotes"])
    return inputs(store, symbol, at, files)
