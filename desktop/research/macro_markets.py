"""Descriptive U.S. market internals and conditional macro exposures.

Daily closes are the local *current* total-return vintage. The date filter does
not make these prices point-in-time. ALFRED macro series, by contrast, are
selected from the vintage visible at the requested New York end-of-day.
"""

import datetime as dt
import math
import re
from zoneinfo import ZoneInfo

import macro_archive

NY = ZoneInfo("America/New_York")
INDEX = {"SPY": "市值加权", "RSP": "等权", "QQQ": "纳斯达克 100", "IWM": "小盘"}
PROXIES = {
    "GLD": "黄金信托",
    "IEF": "7–10 年美债",
    "UUP": "美元指数期货",
    "TLT": "20 年以上美债",
    "SGOV": "0–3 个月美债",
}
SECTOR = {
    "XLK": "信息技术",
    "XLC": "通信服务",
    "XLY": "可选消费",
    "XLP": "必需消费",
    "XLF": "金融",
    "XLI": "工业",
    "XLE": "能源",
    "XLB": "原材料",
    "XLV": "医疗保健",
    "XLU": "公用事业",
    "XLRE": "房地产",
}
RATIOS = {
    "RSP/SPY": "等权 / 市值",
    "IWM/SPY": "小盘 / 大盘",
    "QQQ/SPY": "纳指 / 大盘",
    "XLK/SPY": "科技 / 大盘",
    "XLY/XLP": "可选 / 必需消费",
    "XLF/XLU": "金融 / 公用事业",
    "SMH/QQQ": "半导体 / 纳指",
    "IWD/IWF": "价值 / 成长",
    "MTUM/SPY": "动量 / 大盘",
    "QUAL/SPY": "质量 / 大盘",
    "USMV/SPY": "低波动 / 大盘",
}
ASSETS = sorted(set(INDEX) | set(SECTOR) | {s for r in RATIOS for s in r.split("/")})
FACTORS = {
    "SPY": ("标普 500", "+1%"),
    "DFII10": ("10 年实际利率", "+10 bp"),
    "BAMLH0A0HYM2": ("高收益债利差", "+10 bp"),
    "DTWEXBGS": ("广义美元", "+1%"),
    "DCOILWTICO": ("WTI 原油", "+1%"),
}
CODES = [k for k in FACTORS if k != "SPY"] + ["VIXCLS"]
WINDOWS = (63, 126, 252)
MONTH = 21
HISTORY = 6
VALID = """
    symbol is not null and symbol <> '' and adjustment='all'
    and isfinite(open) and isfinite(high) and isfinite(low) and isfinite(close)
    and low > 0 and high >= greatest(open, close) and low <= least(open, close)
    and volume > 0 and isfinite(volume)
"""


def gain(series, days, n):
    if len(days) <= n:
        return None
    a, b = series.get(days[-n - 1]), series.get(days[-1])
    return 100 * (b / a - 1) if a and b else None


def path(series, days, n=63):
    if len(days) <= n or not (base := series.get(days[-n - 1])):
        return []
    return [
        100 * (series[day] / base - 1) if day in series else None
        for day in days[-n - 1 :]
    ]


def ratio(numerator, denominator):
    return {
        d: numerator[d] / denominator[d] for d in numerator.keys() & denominator.keys()
    }


def realized(series, days, n=20):
    if len(days) <= n:
        return None
    import numpy as np

    values = [series.get(d) for d in days[-n - 1 :]]
    if not all(values):
        return None
    return float(np.std(np.diff(np.log(values)), ddof=1) * math.sqrt(252) * 100)


def asset_rows(names, series, days):
    result = []
    for key, name in names.items():
        values = series.get(key, {})
        rel = ratio(values, series["SPY"])
        result.append(
            {
                "symbol": key,
                "name": name,
                "one": gain(values, days, 1),
                "month": gain(values, days, 20),
                "quarter": gain(values, days, 63),
                "relative": gain(rel, days, 20) if key != "SPY" else None,
                "realized": realized(values, days),
                "path": path(values, days),
            }
        )
    return result


def proxy_rows(series, days):
    """Historical context only. These are ETF prices, never spot or yield series."""
    visible = days[-90:]
    result = []
    for symbol, name in PROXIES.items():
        quotes = series.get(symbol, {})
        rows = [[day, quotes.get(day)] for day in visible]
        result.append(
            {
                "symbol": symbol,
                "name": name,
                "level": quotes.get(days[-1]) if days else None,
                "one": gain(quotes, days, 1),
                "month": gain(quotes, days, 20),
                "quarter": gain(quotes, days, 63),
                "rows": rows if any(v is not None for _, v in rows) else [],
            }
        )
    return result


def relative_rows(series, days):
    result = []
    for key, name in RATIOS.items():
        a, b = key.split("/")
        values = ratio(series.get(a, {}), series.get(b, {}))
        result.append(
            {
                "symbol": key,
                "name": name,
                "level": values.get(days[-1]),
                "one": gain(values, days, 1),
                "month": gain(values, days, 20),
                "quarter": gain(values, days, 63),
                "path": path(values, days),
            }
        )
    return result


def volatility(spy, vix, days):
    """Do not compare a stale VIX close with today's realized volatility."""
    idx = next((i for i in range(len(days) - 1, -1, -1) if days[i] in vix), None)
    if idx is None or idx < len(days) - 6:
        return None
    rv = realized(spy, days[: idx + 1])
    iv = vix[days[idx]]
    return {
        "date": days[idx],
        "implied": iv,
        "realized": rv,
        "difference": None if rv is None else iv - rv,
    }


def _prices(con, files, calendar, symbols, cutoff):
    calendar_dates = con.execute(
        """select distinct try_cast(trade_date as date) as d
           from read_parquet(?) where d <= ?::date order by d desc limit 450""",
        [calendar, cutoff],
    ).fetchall()
    if not calendar_dates:
        return [], {}, None
    days = [str(d[0]) for d in reversed(calendar_dates)]
    rows = con.execute(
        f"""select symbol,trade_date,close,try_cast(ingested_at as timestamptz) as seen
            from read_parquet(?)
            where trade_date between ?::date and ?::date and symbol in (select unnest(?))
              and {VALID}
            qualify row_number() over (partition by symbol,trade_date
              order by seen desc nulls last,feed,open,high,low,close,volume)=1""",
        [files, days[0], days[-1], symbols],
    ).fetchall()
    data = {s: {} for s in symbols}
    sessions = set(days)
    for symbol, day, close, _ in rows:
        date = str(day)[:10]
        if date in sessions:
            data[symbol][date] = float(close)
    last = max(data["SPY"], default="")
    days = [d for d in days if d <= last]
    seen = max(
        (r[3] for r in rows if r[3] is not None and str(r[1])[:10] <= last),
        default=None,
    )
    return days, data, seen.astimezone(NY).strftime("%Y-%m-%d %H:%M") if seen else None


def advance_line(con, files, days):
    """20-session cumulative net advances on comparable local pairs."""
    if len(days) < 21:
        return None
    dates = days[-21:]
    rows = con.execute(
        f"""with dates as (
              select d::date as trade_date,n from unnest(?) with ordinality as t(d,n)
            ), daily as (
              select symbol,n,max(close) as px from read_parquet(?) join dates using(trade_date)
              where trade_date between ?::date and ?::date and {VALID}
              group by symbol,n having count(*)=1
            )
            select a.n,count(*),sum(sign(a.px-b.px))
              from daily a join daily b on a.symbol=b.symbol and a.n=b.n+1
              group by a.n order by a.n""",
        [dates, files, dates[0], dates[-1]],
    ).fetchall()
    if len(rows) != 20:
        return None
    values = [0]
    for _, _, change in rows:
        values.append(values[-1] + int(change))
    return {
        "net": values[-1],
        "path": values,
        "minCoverage": min(x[1] for x in rows),
        "maxCoverage": max(x[1] for x in rows),
    }


def breadth(con, files, days):
    """Local traded securities, including ETFs. Never use today's constituents.

    Count rows and distinct sessions separately via small bitmaps. A duplicate
    cannot offset a missing day. Exclude windows with ambiguous revisions.
    """
    if len(days) < 2:
        return None
    days = days[-252:]
    row = con.execute(
        f"""with dates as (
              select d::date as trade_date, n from unnest(?) with ordinality as t(d,n)
            ), daily as (
              select symbol,n,close as px,volume as vol
              from read_parquet(?) join dates using(trade_date)
              where trade_date between ?::date and ?::date and {VALID}
            ), panel as (
              select symbol,
                max(px) filter(n=1) as latest, max(px) filter(n=2) as prev,
                max(vol) filter(n=1) as vol,
                if(count(*) filter(n<=20)=20 and bit_count(bitstring_agg(n,1,20) filter(n<=20))=20, avg(px) filter(n<=20), null) as ma20,
                if(count(*) filter(n<=50)=50 and bit_count(bitstring_agg(n,1,50) filter(n<=50))=50, avg(px) filter(n<=50), null) as ma50,
                if(count(*) filter(n<=200)=200 and bit_count(bitstring_agg(n,1,200) filter(n<=200))=200, avg(px) filter(n<=200), null) as ma200,
                if(count(*)=252 and bit_count(bitstring_agg(n,1,252))=252, max(px) filter(n>1), null) as hi,
                if(count(*)=252 and bit_count(bitstring_agg(n,1,252))=252, min(px) filter(n>1), null) as lo
              from daily group by symbol having count(*) filter(n<=2)=2
            ) select count(*), count(*) filter(latest>prev), count(*) filter(latest<prev),
              100.0 * sum(if(latest>prev,vol,0)) / nullif(sum(vol),0),
              count(ma20), count(*) filter(latest>ma20),
              count(ma50), count(*) filter(latest>ma50),
              count(ma200), count(*) filter(latest>ma200),
              count(hi), count(*) filter(latest>hi), count(*) filter(latest<lo)
              from panel where latest is not null and prev is not null""",
        [list(reversed(days)), files, days[0], days[-1]],
    ).fetchone()
    if not row or not row[0]:
        return None
    return {
        "total": row[0],
        "advance": row[1],
        "decline": row[2],
        "flat": row[0] - row[1] - row[2],
        "upVolume": float(row[3]),
        "averages": [
            {"days": n, "covered": row[i], "above": row[i + 1]}
            for n, i in ((20, 4), (50, 6), (200, 8))
        ],
        "yearly": row[10],
        "highs": row[11],
        "lows": row[12],
        "line": advance_line(con, files, days),
    }


def _macro_panel(e, cut):
    series, sources = {}, []
    for code in CODES:
        data = macro_archive.load(e, code)
        valid = data and data["since"] <= cut <= data["through"]
        points = macro_archive.visible(data, cut) if valid else {}
        last = max(points, default=None)
        series[code] = {d: row[0] for d, row in points.items()}
        sources.append(
            {
                "code": code,
                "latest": last,
                "vintage": points[last][1] if last else None,
                "since": data["since"] if data else None,
                "through": data["through"] if data else None,
            }
        )
    return series, sources


def _change(code, series, left, right):
    a, b = series.get(left), series.get(right)
    if a is None or b is None:
        return None
    if code in ("DFII10", "BAMLH0A0HYM2"):
        return 10 * (b - a)  # One regressor unit is a ten-basis-point move.
    if a <= 0 or b <= 0:
        return None
    return 100 * (b / a - 1)


def huber(x, y, positions):
    """Huber M fit, approximate sandwich intervals with five-session HAC.

    Zero scores at missing sessions preserve calendar distance for the Bartlett
    kernel. No zero is added to the estimation sample. Coefficients and standard
    errors return to the original units after standardisation.
    """
    import numpy as np

    scale = x.std(axis=0)
    if min(scale) < 1e-9 or y.std() < 1e-9:
        return None
    z = np.column_stack([np.ones(len(y)), (x - x.mean(axis=0)) / scale])
    if np.linalg.cond(z) > 1000:
        return None
    beta = np.linalg.lstsq(z, y, rcond=None)[0]
    for _ in range(80):
        residual = y - z @ beta
        sigma = np.median(abs(residual - np.median(residual))) / 0.67448975
        if sigma < 1e-10:
            return None
        k = 1.345 * sigma
        root = np.sqrt(np.minimum(1.0, k / np.maximum(abs(residual), 1e-12)))
        prev = beta
        beta = np.linalg.lstsq(z * root[:, None], y * root, rcond=None)[0]
        if np.max(abs(prev - beta)) <= 1e-8 * (1 + np.max(abs(beta))):
            break
    else:
        return None
    residual = y - z @ beta
    inliers = z[abs(residual) < k]
    if len(inliers) < z.shape[1] or np.linalg.cond(inliers) > 1000:
        return None
    bread = np.linalg.inv(inliers.T @ inliers)
    scores = np.zeros((int(positions[-1]) + 1, z.shape[1]))
    scores[positions] = z * np.clip(residual, -k, k)[:, None]
    meat = scores.T @ scores
    for lag in range(1, 6):
        gamma = scores[lag:].T @ scores[:-lag]
        meat += (1 - lag / 6) * (gamma + gamma.T)
    cov = bread @ meat @ bread * len(y) / (len(y) - z.shape[1])
    errors = np.sqrt(np.maximum(np.diag(cov)[1:], 0)) / scale
    slopes = beta[1:] / scale
    if not (np.isfinite(slopes).all() and np.isfinite(errors).all()):
        return None
    return slopes, errors


def exposure(symbol, series, macro, days, window):
    """Fixed-length, overlapping windows. Never extend a window over missing rows."""
    import numpy as np

    keys = [code for code in FACTORS if code != "SPY" or symbol != "SPY"]
    unavailable = [k for k in keys if not (series if k == "SPY" else macro).get(k)]
    empty = {"symbol": symbol, "window": window, "rows": [], "samples": 0, "dates": []}
    if unavailable:
        return dict(empty, message="缺少当期版本 · " + "、".join(unavailable))
    if not series.get(symbol):
        return dict(empty, message="本机没有该证券的可用全复权收盘价")
    values = dict(macro, SPY=series["SPY"])
    matrix = np.full((len(days), len(keys) + 1), np.nan)
    for i in range(1, len(days)):
        left, right = days[i - 1 : i + 1]
        if (dt.date.fromisoformat(right) - dt.date.fromisoformat(left)).days > 5:
            continue
        matrix[i, 0] = _change(symbol, series[symbol], left, right)
        for j, key in enumerate(keys, 1):
            matrix[i, j] = _change(key, values[key], left, right)
    valid = np.isfinite(matrix).all(axis=1)
    available = np.flatnonzero(valid)
    if not len(available):
        return dict(empty, message="证券和宏观因子没有完整的相邻交易日截面")
    last = int(available[-1])
    lag = (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[last])).days
    if lag > 14:
        return dict(empty, message="共同样本已滞后超过 14 天，最近一次为 " + days[last])
    minimum = math.ceil(window * 0.8)

    def fit(end):
        start = end - window + 1
        if start < 1:
            return None
        pos = np.flatnonzero(valid[start : end + 1])
        if len(pos) < minimum:
            return None
        sample = matrix[pos + start]
        try:
            return huber(sample[:, 1:], sample[:, 0], pos)
        except np.linalg.LinAlgError:
            return None

    sample = available[available > last - window]
    start, end = days[sample[0]], days[last]
    out = dict(empty, samples=len(sample), start=start, end=end)
    if len(sample) < minimum or last < window:
        return dict(
            out,
            message=f"{window} 日窗口至少需 {minimum} 组完整观测，当前有 {len(sample)} 组",
        )
    current = fit(last)
    if current is None:
        return dict(out, message="变量变化不足、因子高度共线或拟合不稳定，暂停估计")
    beta, error = current
    endpoints = [
        last - i * MONTH for i in range(HISTORY, -1, -1) if last - i * MONTH >= window
    ]
    history = [fit(t) if valid[t] else None for t in endpoints[:-1]] + [current]
    rows = []
    for j, key in enumerate(keys):
        rows.append(
            {
                "code": key,
                "name": FACTORS[key][0],
                "shock": FACTORS[key][1],
                "beta": float(beta[j]),
                "low": float(beta[j] - 1.96 * error[j]),
                "high": float(beta[j] + 1.96 * error[j]),
                "path": [float(value[0][j]) if value else None for value in history],
            }
        )
    return dict(out, rows=rows, dates=[days[t] for t in endpoints], message=None)


def study(p, e):
    """Desktop IPC. A requested symbol is a bound value, never part of SQL text."""
    symbol = p.get("symbol", "QQQ")
    symbol = symbol.strip().upper() if isinstance(symbol, str) else ""
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", symbol):
        raise e.Problem("请输入有效的美股或 ETF 代码")
    window = p.get("window", 126)
    if type(window) is not int or window not in WINDOWS:
        raise e.Problem("窗口支持 63、126 或 252 个交易日")
    now = dt.datetime.now(NY)
    raw = p.get("asof")
    cut = str(now.date()) if raw is None or raw == "" else raw
    try:
        day = dt.date.fromisoformat(cut)
        if str(day) != cut or day > now.date():
            raise ValueError
    except (ValueError, TypeError):
        raise e.Problem("截止日应为美东今天或更早的日期") from None
    if day == now.date() and now.time() < dt.time(16, 15):
        day -= dt.timedelta(days=1)
    output = {"asof": cut, "session": None, "symbol": symbol, "window": window}
    proxies = p.get("only") == "proxies"
    if proxies:
        output = {
            "session": None,
            "stale": True,
            "ingested": None,
            "items": [],
            "method": "本机 ETF 全复权日线 · 事后描述，可能包含后续修订",
        }
    if not p.get("files") or not p.get("calendar"):
        return dict(output, message="请连接包含全复权日线与交易日历的本机行情库")
    import duckdb

    only = p.get("only") == "fit"
    pulse = p.get("only") == "pulse"
    if proxies:
        symbols = ["SPY", *PROXIES]
    elif pulse:
        symbols = ["SPY", "RSP"]
    else:
        symbols = sorted(set(("SPY", symbol) if only else (*ASSETS, symbol)))
    try:
        with duckdb.connect(config={"threads": 2}) as db:
            days, series, ingested = _prices(
                db, p["files"], p["calendar"], symbols, str(day)
            )
            if not days:
                return dict(output, message="该时点缺少 SPY 全复权收盘或交易日历")
            if proxies:
                return dict(
                    output,
                    session=days[-1],
                    ingested=ingested,
                    stale=(day - dt.date.fromisoformat(days[-1])).days > 7,
                    items=proxy_rows(series, days),
                )
            if pulse:
                item = relative_rows(series, days)[0]
                row = {
                    key: item[key]
                    for key in ("symbol", "one", "month", "quarter", "level")
                }
                return {
                    "session": days[-1],
                    "ratio": row,
                    "ingested": ingested,
                    "stale": (day - dt.date.fromisoformat(days[-1])).days > 7,
                }
            if not only:
                output["breadth"] = breadth(db, p["files"], days)
    except duckdb.Error:
        return dict(output, message="行情分区缺失或异常，请检查全复权日线与交易日历")
    macro, sources = _macro_panel(e, cut)
    out = dict(
        output,
        session=days[-1],
        ingested=ingested,
        sources=sources,
        stale=(day - dt.date.fromisoformat(days[-1])).days > 7,
        fit=exposure(symbol, series, macro, days, window),
    )
    if not only:
        sectors = asset_rows(SECTOR, series, days)
        out.update(
            indices=asset_rows(INDEX, series, days),
            ratios=relative_rows(series, days),
            sectors=sorted(
                sectors,
                key=lambda row: (
                    row["relative"] is None,
                    -(row["relative"] or 0),
                    row["symbol"],
                ),
            ),
            volatility=volatility(series["SPY"], macro["VIXCLS"], days),
        )
    return out
