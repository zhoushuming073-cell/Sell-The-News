"""Portfolio analytics. Zero risk-free rate, 252 sessions a year."""

from statistics import fmean, stdev, variance, covariance
from math import sqrt, floor, isfinite, erfc
from collections import Counter


def ratio(a, b):
    return a / b if b is not None and abs(b) > 1e-12 else None


def percentile(xs, p):
    """Linear historical percentile with a stable result for small samples."""
    if not xs:
        return None
    ys = sorted(xs)
    pos = (len(ys) - 1) * p
    lo = floor(pos)
    hi = min(lo + 1, len(ys) - 1)
    return ys[lo] + (ys[hi] - ys[lo]) * (pos - lo)


def risk(xs):
    sd = stdev(xs) if len(xs) > 1 else 0
    return ratio(fmean(xs) * sqrt(252), sd), sd * sqrt(252) if len(xs) > 1 else None


def periods(days, start):
    def group(size):
        base = last = start
        values = {}
        for row in days:
            key = row["date"][:size]
            if key not in values:
                base = last
            last = row["equity"]
            values[key] = last / base - 1
        return values

    return dict(months=group(7), years=group(4))


def histogram(trades):
    if not trades:
        return {}
    xs = [t["ret"] for t in trades]
    width = max(0.02, (max(xs) - min(xs)) / 18)
    bins = Counter(floor(x / width) for x in xs)
    return {
        f"{i * width:.2%} ~ {(i + 1) * width:.2%}": bins[i]
        for i in range(min(bins), max(bins) + 1)
    }


def _stress(daily, final, engine):
    """Return deterministic scenario losses from the realised return path.

    These are deliberately simple historical and volatility shocks. They are
    labelled scenarios in the report and never presented as a forecast.
    """
    if not daily or final <= 0:
        return []
    sd = stdev(daily) if len(daily) > 1 else 0.0
    worst = min(daily)
    shock = max(-0.99, -2 * sd)
    scenarios = [
        ("单日 -2σ", shock),
        ("历史最差日", worst),
    ]
    if len(daily) >= 5:
        five = [_compound(daily[i : i + 5]) for i in range(len(daily) - 4)]
        scenarios.append(("连续5日最差", min(five)))
    cost = -(float(getattr(engine, "notional", 0.0)) * 10 / 10000)
    scenarios.append(("成本冲击 +10bp", cost / final))
    return [
        {
            "name": name,
            "return": ret,
            "impact": final * ret,
        }
        for name, ret in scenarios
    ]


def _compound(xs):
    value = 1.0
    for x in xs:
        value *= 1 + x
    return value - 1


def _attribution(trades, capital):
    """Aggregate realised P&L and costs by symbol for audit-friendly review."""
    rows = {}
    for trade in trades:
        symbol = str(trade.get("symbol", "未知"))
        row = rows.setdefault(
            symbol,
            dict(
                symbol=symbol, trades=0, gross=0.0, net=0.0, fees=0.0, slip=0.0, wins=0
            ),
        )
        row["trades"] += 1
        row["gross"] += float(trade.get("gross", 0.0))
        row["net"] += float(trade.get("net", 0.0))
        row["fees"] += float(trade.get("fee", 0.0))
        row["slip"] += float(trade.get("slip", 0.0))
        row["wins"] += int(float(trade.get("net", 0.0)) > 0)
    result = []
    for row in rows.values():
        row["contribution"] = ratio(row["net"], capital)
        row["winRate"] = ratio(row["wins"], row["trades"])
        del row["wins"]
        result.append(row)
    return sorted(result, key=lambda row: (-abs(row["net"]), row["symbol"]))


def summary(engine):
    start = engine.cfg["capital"]
    last = peak = prev = start
    days = engine.days
    if not days:
        raise ValueError("没有有效交易日，无法生成绩效报告")
    daily = []
    index = []
    active = []
    underwater = 0
    max_underwater = 0
    max_exposure = 0.0
    for row in days:
        v = row["equity"]
        if v <= 0:
            raise ValueError("账户净值非正，无法生成绩效报告")
        peak = max(peak, v)
        daily.append(v / last - 1)
        try:
            bench = row["bench"][engine.cfg["benchmark"]]
        except KeyError as exc:
            raise ValueError("基准缺少有效净值序列") from exc
        index.append(bench / prev - 1)
        active.append(daily[-1] - index[-1])
        underwater = underwater + 1 if v < peak else 0
        max_underwater = max(max_underwater, underwater)
        max_exposure = max(max_exposure, sum(h["value"] for h in row["holdings"]) / v)
        prev = bench
        sharpe, vol = risk(daily[-63:]) if len(daily) >= 63 else (None, None)
        row.update(
            daily=daily[-1],
            drawdown=v / peak - 1,
            ret=v / start - 1,
            excess=(v - bench) / start,
            invested=sum(h["value"] for h in row["holdings"]) / v,
            receivableRatio=row.get("receivable", 0) / v,
            cashRatio=row["cash"] / v,
            rolling=sharpe,
            vol=vol,
        )
        last = v
    n = len(days)
    trades = engine.trades
    # Closed-trade statistics intentionally exclude positions still open at
    # the end of the sample. Report their marked-to-market PnL separately so
    # a strong final NAV cannot be mistaken for fully realized performance.
    open_positions = getattr(engine, "positions", {})
    open_lots = getattr(engine, "lots", {})
    open_count = 0
    open_pnl = 0.0
    open_notional = 0.0
    for symbol, lots in open_lots.items():
        mark = open_positions.get(symbol, {}).get("price")
        if mark is None:
            continue
        for lot in lots:
            qty = float(lot.get("qty", 0))
            if abs(qty) <= 1e-8:
                continue
            open_count += 1
            open_notional += abs(float(mark) * qty)
            open_pnl += (
                (float(mark) - float(lot["basis"])) * qty
                + float(lot.get("income", 0))
                + float(lot.get("splitCash", 0))
                - float(lot.get("splitCost", 0))
                - float(lot.get("fee", 0))
            )
    wins = [t["net"] for t in trades if t["net"] > 0]
    losses = [-t["net"] for t in trades if t["net"] < 0]
    sharpe, vol = risk(daily)
    downside_daily = sqrt(fmean(min(0, x) ** 2 for x in daily))
    downside_annual = downside_daily * sqrt(252)
    dd = min(r["drawdown"] for r in days)
    q05 = percentile(daily, 0.05)
    tail = [x for x in daily if q05 is not None and x <= q05]
    tracking_error = stdev(active) * sqrt(252) if len(active) > 1 else None
    sd = stdev(daily) if len(daily) > 1 else None
    mean = fmean(daily)
    # Approximate finite-sample uncertainty under IID daily returns. The
    # interval is explicitly labelled approximate in the report because
    # autocorrelation, regime changes and parameter selection are not modeled.
    raw_sharpe = ratio(mean, sd)
    sharpe_se = (
        sqrt((1 + 0.5 * raw_sharpe**2) / n) * sqrt(252)
        if raw_sharpe is not None and n > 1
        else None
    )
    sharpe_t = raw_sharpe * sqrt(n) if raw_sharpe is not None else None
    sharpe_p = erfc(abs(sharpe_t) / sqrt(2)) if sharpe_t is not None else None
    skew = fmean((x - mean) ** 3 for x in daily) / sd**3 if sd and sd > 1e-12 else None
    beta = (
        covariance(daily, index) / variance(index)
        if n > 1 and variance(index) > 0
        else None
    )
    alpha = (fmean(daily) - beta * fmean(index)) * 252 if beta is not None else None
    try:
        cagr = (last / start) ** (252 / n) - 1
    except OverflowError:
        cagr = None
    if cagr is not None and not isfinite(cagr):
        cagr = None
    return dict(
        capital=start,
        final=last,
        profit=last - start,
        total=last / start - 1,
        cagr=cagr,
        drawdown=dd,
        sharpe=sharpe,
        sharpeSe=sharpe_se,
        sharpeCi95Low=sharpe - 1.96 * sharpe_se
        if sharpe is not None and sharpe_se is not None
        else None,
        sharpeCi95High=sharpe + 1.96 * sharpe_se
        if sharpe is not None and sharpe_se is not None
        else None,
        sharpeTStat=sharpe_t,
        sharpePValue=sharpe_p,
        observations=n,
        vol=vol,
        sortino=ratio(fmean(daily) * 252, downside_annual),
        calmar=ratio(cagr, abs(dd)) if cagr is not None else None,
        alpha=alpha,
        beta=beta,
        trackingError=tracking_error,
        information=ratio(
            fmean(active) * sqrt(252), stdev(active) if len(active) > 1 else None
        ),
        var95=max(0.0, -(q05 or 0.0)),
        cvar95=max(0.0, -fmean(tail)) if tail else None,
        skew=skew,
        bestDay=max(daily),
        worstDay=min(daily),
        positiveDays=sum(x > 0 for x in daily),
        negativeDays=sum(x < 0 for x in daily),
        maxDrawdownDays=max_underwater,
        maxExposure=max_exposure,
        costBps=ratio(engine.fees + engine.slippage, engine.notional) * 10000
        if engine.notional
        else None,
        count=len(trades),
        openPositions=open_count,
        openPnl=open_pnl,
        openNotional=open_notional,
        win=ratio(len(wins), len(trades)),
        payoff=fmean(wins) / fmean(losses) if wins and losses else None,
        pf=ratio(sum(wins), sum(losses)),
        expectancy=ratio(sum(wins) - sum(losses), len(trades)),
        meanDays=fmean(t["days"] for t in trades) if trades else None,
        turnover=engine.notional / fmean(d["equity"] for d in days),
        utilization=fmean(d["invested"] for d in days),
        fees=engine.fees,
        slip=engine.slippage,
        conflicts=engine.conflicts,
    )
