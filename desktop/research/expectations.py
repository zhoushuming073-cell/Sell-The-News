"""Reported analyst estimates are kept separate from user scenarios and market-implied growth."""

import datetime as dt
import json
import math
import urllib.parse
import urllib.request
from http.client import HTTPException

from common import encode, now, stamp, ticker
from news import NoRedirect


def _number(value):
    if value in ("", "None", "-", None):
        return None
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError("一致预期含无效数值")
    return float(value)


def parse(payload, symbol, received):
    """Parse an Alpha Vantage response. Prior snapshots in today's feed are only known today."""
    if payload.get("symbol") != ticker(symbol) or not payload.get("estimates"):
        raise ValueError("未取得该证券的一致预期，请检查证券代码、API 权限与配额")
    rows = []
    for row in payload["estimates"]:
        horizon = row["horizon"]
        if horizon not in ("fiscal year", "fiscal quarter"):
            continue
        period = dt.date.fromisoformat(row["date"]).isoformat()
        eps = _number(row.get("eps_estimate_average"))
        revenue = _number(row.get("revenue_estimate_average"))
        previous = _number(row.get("eps_estimate_average_30_days_ago"))
        if eps is None and revenue is None:
            continue
        rows.append(
            {
                "period": period,
                "horizon": horizon,
                "eps": eps,
                "revenue": revenue,
                "epsCount": _number(row.get("eps_estimate_analyst_count")),
                "revenueCount": _number(row.get("revenue_estimate_analyst_count")),
                "change30": eps - previous
                if previous is not None and eps is not None
                else None,
                "available": stamp(received),
                "source": "Alpha Vantage · EARNINGS_ESTIMATES",
            }
        )
    if not rows:
        raise ValueError("预期表缺少可用的营收与 EPS")
    return rows


def fetch(symbol, key):
    symbol = ticker(symbol)
    if not key or not key.isalnum() or len(key) > 128:
        raise ValueError("请填写有效的 Alpha Vantage Key")
    query = urllib.parse.urlencode(
        {"function": "EARNINGS_ESTIMATES", "symbol": symbol, "apikey": key}
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(
            "https://www.alphavantage.co/query?" + query, timeout=15
        ) as r:
            payload = json.loads(r.read(3000000))
    except (
        HTTPException,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
    ):
        raise ValueError("一致预期连接失败，请核对网络或稍后重试") from None
    return parse(payload, symbol, now())


def run(store, p, at):
    symbol = ticker(p["symbol"])
    if p.get("action") == "sync":
        if p.get("at"):
            raise ValueError("回放期间不能获取当前预期")
        rows = fetch(symbol, p.get("key", "").strip())
        at = rows[0]["available"]
        with store.db:
            store.put(
                "estimates",
                symbol,
                "consensus",
                at[:10],
                None,
                at,
                rows[0]["source"],
                encode(rows),
                rows,
            )
    versions = store.read("estimates", at, symbol)
    return versions[0]["data"] if versions else []
