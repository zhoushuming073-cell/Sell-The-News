"""Portfolio analytics. Zero risk-free rate, 252 sessions a year."""

from statistics import fmean, stdev, variance, covariance
from math import sqrt, floor, isfinite
from collections import Counter


def ratio(a, b):
    return a / b if b is not None and abs(b) > 1e-12 else None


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


def summary(engine):
    start = engine.cfg["capital"]
    last = peak = prev = start
    days = engine.days
    daily = []
    index = []
    for row in days:
        v = row["equity"]
        peak = max(peak, v)
        daily.append(v / last - 1)
        bench = row["bench"][engine.cfg["benchmark"]]
        index.append(bench / prev - 1)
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
    wins = [t["net"] for t in trades if t["net"] > 0]
    losses = [-t["net"] for t in trades if t["net"] < 0]
    sharpe, vol = risk(daily)
    downside = sqrt(fmean(min(0, x) ** 2 for x in daily))
    dd = min(r["drawdown"] for r in days)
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
        vol=vol,
        sortino=ratio(fmean(daily) * sqrt(252), downside),
        calmar=ratio(cagr, abs(dd)) if cagr is not None else None,
        alpha=alpha,
        beta=beta,
        count=len(trades),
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
