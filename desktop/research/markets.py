"""Session-aligned ETF research. Regime data always cut before the entry session."""

import statistics
import economy as m

ASSETS = {
    "SPY": "标普 500",
    "QQQ": "纳斯达克 100",
    "IEF": "7–10 年美债",
    "UUP": "美元指数期货",
    "GLD": "黄金",
    "USO": "原油期货",
    "DBC": "大宗商品",
}
FACTORS = {
    "INDPRO": "工业产出同比",
    "CPIAUCSL": "CPI 同比",
    "UNRATE": "失业率",
    "PAYEMS": "新增非农",
    "NFCI": "金融条件 NFCI",
}


def prices(p):
    empty = dict(days=[], data={}, meta=None)
    if not p.get("files") or not p.get("calendar"):
        return empty
    import duckdb

    try:
        with duckdb.connect(config={"threads": 2}) as c:
            rows = c.execute(
                """select symbol, trade_date, close, ingested_at from read_parquet(?)
                where symbol in ('SPY','QQQ','IEF','GLD','UUP','USO','DBC') and close>0 and isfinite(close)
                qualify row_number() over(partition by symbol,trade_date order by ingested_at desc,feed desc,close desc)=1
                order by trade_date""",
                [p["files"]],
            ).fetchall()
            days = [
                str(x[0])[:10]
                for x in c.execute(
                    "select distinct trade_date from read_parquet(?) order by trade_date",
                    [p["calendar"]],
                ).fetchall()
            ]
        data = {s: {} for s in ASSETS}
        for k, d, v, _ in rows:
            data[k][str(d)[:10]] = float(v)
        meta = dict(
            start=min(data["SPY"]),
            end=max(data["SPY"]),
            ingested=max(str(x[3]) for x in rows),
        )
        return dict(days=days, data=data, meta=meta)
    except (duckdb.Error, ValueError):
        return empty


def gain(series, a, b):
    if a in series and b in series:
        return (series[b] / series[a] - 1) * 100


def reaction(bars, d):
    days = bars["days"]
    if d not in days:
        return {}
    i = days.index(d)

    def at(n):
        return days[i + n] if 0 <= i + n < len(days) else None

    return {
        s: [gain(v, at(a), at(b)) for a, b in [(-5, -1), (-1, 0), (-1, 1), (-1, 5)]]
        for s, v in bars["data"].items()
    }


def regime(g, i):
    if g is None or i is None or abs(g) < 1e-8 or abs(i) < 1e-8:
        return "待确认"
    if g > 0:
        return "Reflation" if i > 0 else "Goldilocks"
    return "Stagflation" if i > 0 else "Deflation"


def diff(x, y):
    if x is not None and y is not None:
        return x - y


def signals(indices, cut):
    # No last-observation carry across long gaps. Match growth and price observation months.
    data = {k: m.snapshot(v, cut) for k, v in indices.items()}
    dates = {k: max(v, default="") for k, v in data.items()}
    obs = min(dates["INDPRO"], dates["CPIAUCSL"])

    def get(k, d):
        if not d or d < m.shift(cut, -3):
            return None
        return m.transform(data[k], d, m.CAT[k][3])

    values = {k: get(k, d) for k, d in dates.items()}

    def pair(k):
        if not obs or obs < m.shift(cut, -3):
            return [None, None]
        return [m.transform(data[k], m.shift(obs, n), "yoy") for n in [0, -3]]

    gy, iy = pair("INDPRO"), pair("CPIAUCSL")
    g, i = diff(*gy), diff(*iy)
    jobs = dates["PAYEMS"]
    avg = None
    if jobs and jobs >= m.shift(cut, -3):
        x = diff(data["PAYEMS"][jobs], data["PAYEMS"].get(m.shift(jobs, -3)))
        if x is not None:
            avg = x / 3
    fd = dates["NFCI"]
    fc = (
        diff(values["NFCI"], data["NFCI"].get(m.day(fd, -28)))
        if fd and fd >= m.day(cut, -21)
        else None
    )
    ud = dates["UNRATE"]
    unemployment = (
        diff(values["UNRATE"], data["UNRATE"].get(m.shift(ud, -3))) if ud else None
    )
    return dict(
        cut=cut,
        dates=dates,
        values=values,
        obs=obs,
        gy=gy,
        iy=iy,
        g=g,
        i=i,
        avg=avg,
        fc=fc,
        unemployment=unemployment,
        state=regime(g, i),
    )


def rolling(rows, n):
    for i, row in enumerate(rows):
        row["corr"] = {}
        if i < n - 1:
            continue
        subset = rows[i - n + 1 : i + 1]
        if m.shift(subset[0]["date"], n - 1)[:7] != row["date"][:7]:
            continue
        for k in FACTORS:
            x = [z["changes"][k] for z in subset]
            if None in x or len(set(x)) < 2:
                continue
            for s in ASSETS:
                y = [z["ret"].get(s) for z in subset]
                if None in y or len(set(y)) < 2:
                    continue
                row["corr"][k + s] = statistics.correlation(x, y)


def study(p, e):
    n = p.get("window", 12)
    if n not in [6, 12, 24, 36]:
        raise e.Problem("请选择有效的相关窗口")
    hs = m.parallel(e, FACTORS, lambda k: m.history(e, k, p.get("refresh")))
    indices = {k: m.indexed((h or {}).get("rows", [])) for k, h in hs.items()}
    now = str(m.today())
    live = signals(indices, m.day(now, -1))
    bars = prices(p)
    # Use the actual last NYSE session only after a later calendar month is present.
    month = {d[:7]: d for d in bars["days"] if d <= now}
    ends = list(month.values())[:-1]
    if not ends and not bars["meta"]:
        ends = [m.day(m.shift(now, -a), -1) for a in range(71, -1, -1)]
    rows = []
    for d in ends[-74:]:
        if bars["meta"] and (d < bars["meta"]["start"] or d > bars["meta"]["end"]):
            continue
        row = signals(indices, m.day(d, -1))
        prev = rows[-1] if rows and m.shift(d, -1)[:7] == rows[-1]["date"][:7] else None
        row["date"] = d
        row["changes"] = {
            k: diff(v, prev["values"][k]) if prev else None
            for k, v in row["values"].items()
        }
        row["ret"] = (
            {k: gain(series, prev["date"], d) for k, series in bars["data"].items()}
            if prev
            else {}
        )
        row["forward"] = {}
        if prev:
            prev["forward"] = row["ret"]
        rows.append(row)
    rolling(rows, n)
    return dict(
        rows=rows,
        live=live,
        assets=ASSETS,
        market=bars["meta"],
        factors=FACTORS,
        window=n,
        sources={
            k: dict(fetched=h["fetched"], stale=bool(h.get("stale"))) if h else None
            for k, h in hs.items()
        },
    )
