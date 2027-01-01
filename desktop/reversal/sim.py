"""Independent minute-path simulation. No LEAN order, leverage or broker."""

from datetime import datetime, timezone
import math
import numpy as np
from data import read


def _stamp(value):
    """Parse a label timestamp into an aware UTC datetime.

    Published labels currently use New York wall-clock strings without an
    offset.  We keep those values comparable with offset-bearing strings by
    treating a naive value as UTC, which preserves the ordering of all labels
    from one published run and avoids mixed aware/naive comparisons.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def candidates(rows, labels, stage):
    seen = set()
    for r, q in sorted(zip(rows, labels), key=lambda z: (z[0]["at"], z[0]["symbol"])):
        if stage == "超跌":
            if (r["features"]["dd"] or 0) > -0.04:
                continue
        elif stage not in r["signals"]:
            continue
        if r["event"] in seen:
            continue
        seen.add(r["event"])
        yield r, q


def simulate(items, cash=10000, bp=5, buy=0, sell=0, fraction=False, scenario=None):
    try:
        cash, bp, buy, sell = (float(v) for v in (cash, bp, buy, sell))
    except (TypeError, ValueError):
        raise ValueError("无效资金或费率") from None
    if (
        not all(math.isfinite(v) for v in (cash, bp, buy, sell))
        or cash <= 0
        or not (0 <= bp < 10000)
        or buy < 0
        or sell < 0
    ):
        raise ValueError("无效资金或费率")
    init = cash
    gross = fees = turn = 0.0
    high = cash
    dd = 0.0
    busy = None
    skip = unknown = 0
    trades = []
    for r, q in items:
        t = q.get(scenario, q)
        # Unknown and censored labels must not terminate the simulation.  A
        # single unresolved event can otherwise hide every later trade and
        # make the result depend on input ordering.
        if t.get("status") not in ("确定", "歧义"):
            unknown += 1
            continue
        entry = _stamp(t.get("entry_at"))
        exit_ = _stamp(t.get("exit_at"))
        if entry is None or exit_ is None or (busy is not None and entry < busy):
            skip += 1
            continue
        if exit_ < entry:
            skip += 1
            continue
        try:
            p = float(t["P0"])
            outcome = float(t["gross"])
        except (KeyError, TypeError, ValueError):
            skip += 1
            continue
        if not math.isfinite(p) or p <= 0 or not math.isfinite(outcome):
            skip += 1
            continue
        cost = bp / 10000
        qty = max(0, (cash - buy) / (p * (1 + cost)))
        if not fraction:
            qty = math.floor(qty)
        if qty <= 0 or cash <= buy + sell:
            skip += 1
            continue
        notional = qty * p
        g = notional * outcome
        fee = buy + sell + cost * (2 * notional + g)
        net = g - fee
        fees += fee
        gross += g
        turn += notional * 2 + g
        cash += net
        high = max(cash, high)
        dd = min(dd, cash / high - 1)
        busy = exit_
        trades.append(
            dict(
                minutes=int((exit_ - entry).total_seconds() / 60),
                symbol=r["symbol"],
                at=r["at"],
                entry=t["entry_at"],
                exit=t["exit_at"],
                net=net,
                capital=notional,
                qty=qty,
                ambiguous=t["status"] == "歧义",
            )
        )
    return dict(
        holding=float(np.mean([t["minutes"] for t in trades])) if trades else None,
        trades=len(trades),
        skips=skip,
        unresolved=unknown,
        gross=gross / init,
        net=cash / init - 1,
        cost=fees,
        expected=(cash - init) / len(trades) if trades else None,
        drawdown=dd,
        turnover=turn / init,
        loss=min([t["net"] for t in trades], default=None),
        use=np.mean([t["capital"] / init for t in trades]) if trades else 0,
        ledger=trades,
    )


def compare(rows, labels, opts):
    items = {
        k: list(candidates(rows, labels, k))
        for k in ["触带", "止跌", "局部转涨", "超跌"]
    }
    base = {r["event"]: (r, q) for r, q in items["触带"] if q.get("status") == "确定"}
    result = {}
    for name, signals in items.items():
        paired = {
            r["event"]: (r, q)
            for r, q in signals
            if r["event"] in base and q.get("P0") is not None
        }
        miss = [q for k, (r, q) in base.items() if k not in paired]
        prices = [q["P0"] / base[k][1]["P0"] - 1 for k, (r, q) in paired.items()]
        lag = [(r["j"] - base[k][0]["j"]) * 5 for k, (r, q) in paired.items()]
        wins = [q["y"] == 0 for r, q in signals if q.get("status") == "确定"]
        scenarios = {
            "零成本": {"bp": 0},
            "基点": {"bp": float(opts.get("bp", 5))},
            "延后5分钟": {"scenario": "delay"},
            "歧义乐观": {"scenario": "optimistic"},
            "固定费用": dict(
                cash=float(opts.get("cash", 300)),
                buy=float(opts.get("buy", 2)),
                sell=float(opts.get("sell", 1.99)),
                bp=0,
            ),
        }
        result[name] = dict(
            n=len(signals),
            hit=float(np.mean(wins)) if wins else None,
            missed=sum(q["y"] == 0 for q in miss),
            avoided=sum(q["y"] == 1 for q in miss),
            noTrade=len(miss) / len(base) if base else None,
            lag=float(np.mean(lag)) if lag else None,
            price=float(np.mean(prices)) if prices else None,
            scenarios={
                k: simulate(signals, **v, fraction=bool(opts.get("fraction")))
                for k, v in scenarios.items()
            },
        )
    if "超跌" in result:
        for k in ["price", "lag", "noTrade", "missed", "avoided"]:
            result["超跌"][k] = None
    return result


def run(m, path, opts):
    info = read(path / "manifest.json")
    if info["fp"] != m.fp:
        raise ValueError("源已变化，先重训后比较")
    rows = []
    labels = []
    for s in info["options"]["symbols"]:
        for r, q in zip(
            read(path / s / "observations.json"), read(path / s / "labels.json")
        ):
            if (
                any(
                    f["test"]["first"] <= r["at"] <= f["test"]["last"]
                    for f in info["folds"]
                )
                and q.get("label_end", "")[:10] < info["holdout"]
            ):
                rows.append(r)
                labels.append(q)
    if not rows:
        raise ValueError("无折外事件")
    dates = sorted(set(r["day"] for r in rows))
    spy = m.query(
        "select close from read_parquet(?) where symbol='SPY' and trade_date in (select unnest(?)::date) order by trade_date",
        [m.files["raw"], dates],
    )
    return dict(
        options=opts,
        strategies=compare(rows, labels, opts),
        cash=0,
        spy=float(spy.close.iloc[-1] / spy.close.iloc[0] - 1) if len(spy) > 1 else None,
        start=dates[0],
        end=dates[-1],
    )
