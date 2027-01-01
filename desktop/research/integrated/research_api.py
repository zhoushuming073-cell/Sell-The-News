"""Portable, stateless JSON API for external desktop clients. No network or database access."""

import datetime as dt
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import industry
import news
import regime
import signals
import valuation
import event_study
from common import NY, encode, stamp, ticker


def _visible(record, at):
    if not record:
        return None
    available = stamp(record["available"])
    published = stamp(record.get("published", available))
    if max(published, available) > at:
        return None
    if not str(record.get("source") or "").strip():
        raise ValueError("估值输入需要来源")
    return dict(
        **{k: v for k, v in record.items() if k not in ("available", "published")},
        published=published,
        available=max(published, available),
    )


def company(at, quote=None, assumptions=None, target=None):
    """Treat the analyst target and the model as different dated observations."""
    at = stamp(at)
    q = _visible(quote, at)
    if (
        q
        and (
            dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(q["published"])
        ).days
        > 5
    ):
        q = None
    price = valuation.number(q["price"], "参考价") if q else None
    saved = _visible(assumptions, at)
    consensus = _visible(target, at)
    if saved:
        saved["data"] = valuation.assumptions(saved["data"])
    if consensus:
        consensus["data"] = {
            "mean": valuation.number(consensus["mean"], "平均目标价"),
            "manual": False,
            "external": True,
        }
    f = valuation.score(saved, consensus, at, price)
    if f["available"]:
        f["available"] = max(f["available"], q["available"])
    return {
        "quote": q,
        "assumptions": saved,
        "target": consensus,
        "model": valuation.model(saved["data"], price) if saved else None,
        "factor": f,
    }


def evaluate(snapshot):
    """Compute one symbol's as-of report with caller-owned data and optional settled forecasts."""
    if snapshot.get("version") != 1:
        raise ValueError("目前支持 version=1")
    symbol, at = ticker(snapshot["symbol"]), stamp(snapshot["at"])
    events = snapshot.get("events", {})
    headlines = news.aggregate(events.get(symbol, []), at)
    environment = regime.evaluate(at, **snapshot.get("market", {"trading_day": None}))
    network = snapshot.get("network", {})
    comparison = industry.evaluate(
        symbol,
        at,
        network.get("peers", []),
        network.get("filings", []),
        network.get("edges", []),
        events,
        network.get("form", "10-Q"),
    )
    valuation_panel = company(at, **snapshot.get("company", {}))
    factors = {
        "news": {k: v for k, v in headlines.items() if k != "events"},
        "valuation": valuation_panel["factor"],
        "macro": environment["factor"],
        "industry": comparison["factor"],
    }
    result = signals.evaluate(
        at, snapshot.get("bars", []), factors, snapshot.get("history", [])
    )
    event_report = event_study.study(
        events.get(symbol, []),
        snapshot.get("bars", []),
        snapshot.get("benchmarkBars", []),
        at=at,
        windows=snapshot.get("eventWindows", (1, 5, 20)),
    )
    return {
        "version": 1,
        "symbol": symbol,
        "at": at,
        "day": str(dt.datetime.fromisoformat(at).astimezone(NY).date()),
        "news": headlines,
        "company": valuation_panel,
        "market": environment,
        "industry": comparison,
        "factors": factors,
        "result": result,
        "eventStudy": event_report,
    }


if __name__ == "__main__":
    try:
        print(encode(evaluate(json.load(sys.stdin))))
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        # Keep the error payload machine-readable without echoing raw client data.
        message = (
            str(exc)
            if isinstance(exc, ValueError)
            and any("\u4e00" <= c <= "\u9fff" for c in str(exc))
            else "请检查输入结构、时点及数值"
        )
        print(encode({"error": message[:220]}))
        sys.exit(1)
