"""Adapter from the optional workbench store to the stateless signals API."""

import datetime as dt

import industry
import market_inputs
import news
import regime
import valuation
from common import NY, encode, now, stamp, ticker


def _sessions(files, at):
    """Include the next session when the local calendar already contains it."""
    if not files.get("calendar"):
        return []
    import duckdb

    day = dt.datetime.fromisoformat(at).astimezone(NY).date()
    with duckdb.connect(
        config={
            "threads": 2,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as db:
        return [
            str(d)
            for (d,) in db.execute(
                "SELECT DISTINCT trade_date::DATE AS day FROM read_parquet(?) WHERE trade_date::DATE BETWEEN ? AND ? ORDER BY day",
                [
                    files["calendar"],
                    day - dt.timedelta(days=550),
                    day + dt.timedelta(days=10),
                ],
            ).fetchall()
        ]


def _history(snapshots, bars, at):
    """One immutable forecast per target session, paired only with a matured open-to-close sign."""
    by_day = {r["date"]: r for r in bars}
    history = []
    for row in snapshots:
        price = by_day.get(row["ref"])
        if (
            not price
            or row["available"] >= stamp(row["ref"] + "T09:30")
            or price["available"] > at
        ):
            continue
        history.append(
            {
                "date": row["ref"],
                "asOf": row["available"],
                "available": price["available"],
                "scores": row["data"]["scores"],
                "actual": (price["close"] > price["open"])
                - (price["close"] < price["open"]),
            }
        )
    return sorted(history, key=lambda r: r["date"])


def run(store, p, at, files):
    import signals

    symbol = ticker(p["symbol"])
    action = p.get("action", "read")
    if action not in ("read", "archive") or (action == "archive" and p.get("at")):
        raise ValueError("历史回放只读")
    bars, warnings = market_inputs.bars(files, symbol, at)
    price = bars[-1]["close"] if bars else None
    events = news.factor(store, symbol, at)
    environment = regime.inputs(store, symbol, at, files)
    factors = {
        "news": {k: v for k, v in events.items() if k != "events"},
        "valuation": valuation.factor(store, symbol, at, price),
        "macro": environment["macroFactor"],
        "industry": industry.factor(store, symbol, at),
    }
    if price and factors["valuation"]["available"]:
        factors["valuation"]["available"] = max(
            factors["valuation"]["available"], bars[-1]["available"]
        )
    snapshots = store.read("forecast_v1", at, symbol)
    history = _history(snapshots, bars, at)
    result = signals.evaluate(at, bars, factors, history)
    sessions = sorted(set(_sessions(files, at)).union(files.get("sessions", [])))
    target = next((d for d in sessions if stamp(d + "T09:30") > at), None)
    prior = next((r for r in snapshots if r["ref"] == target), None)
    locked = (
        {
            "at": prior["available"],
            "buy": prior["data"]["output"]["buy"],
            "sell": prior["data"]["output"]["sell"],
        }
        if prior
        else None
    )
    if action == "archive":
        if not target or result["buy"] is None:
            raise ValueError("需要有效强度以及覆盖下次开盘的交易日历")
        payload = {
            "scores": {
                k: v["score"]
                for k, v in factors.items()
                if result["weights"].get(k, 0) > 0
            },
            "inputs": factors,
            "output": result,
            "at": at,
        }
        with store.db:
            store.db.execute("BEGIN IMMEDIATE")
            saved = now()
            if saved >= stamp(target + "T09:30"):
                raise ValueError("已越过开盘，请刷新后重试")
            if store.db.execute(
                "SELECT 1 FROM records WHERE kind='forecast_v1' AND symbol=? AND ref=?",
                (symbol, target),
            ).fetchone():
                raise ValueError("该交易日已有锁定的预测")
            store.put(
                "forecast_v1",
                symbol,
                target,
                target,
                at,
                saved,
                "local:daily",
                encode(payload),
                payload,
            )
        locked = {"at": saved, "buy": result["buy"], "sell": result["sell"]}
    return {
        "at": at,
        "symbol": symbol,
        "target": target,
        "archived": locked is not None,
        "locked": locked,
        "history": len(history),
        "result": result,
        "factors": factors,
        "events": events["events"][:12],
        "session": environment["session"],
        "price": price,
        "day": bars[-1]["date"] if bars else None,
        "warnings": warnings + environment["issues"],
    }
