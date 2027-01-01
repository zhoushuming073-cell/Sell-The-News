"""Deterministic local paper portfolio ledger.

This module never submits orders to a broker. It records explicit paper trades,
marks positions with caller-provided prices, and evaluates simple risk limits.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import math
import re
import uuid

SYMBOL = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
SCHEMA = "stn.paper-portfolio/v1"
DEFAULT_LIMITS = {"maxGross": 1.0, "maxNameWeight": 0.25, "maxTurnover": None}


def _number(value, name, *, positive=False, nonnegative=False):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name}必须是数字")
    if not math.isfinite(value) or (positive and value <= 0) or (nonnegative and value < 0):
        raise ValueError(f"{name}数值无效")
    return value


def _stamp(value=None):
    if value:
        return str(value)
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create(name, capital, limits=None, *, ident=None, created=None):
    title = str(name or "纸面组合").strip()
    if not title or len(title) > 80:
        raise ValueError("组合名称无效")
    cash = _number(capital, "初始资金", positive=True)
    merged = dict(DEFAULT_LIMITS)
    if limits:
        for key in merged:
            if key in limits and limits[key] is not None:
                merged[key] = _number(limits[key], key, nonnegative=True)
    if merged["maxGross"] <= 0 or merged["maxNameWeight"] <= 0 or merged["maxNameWeight"] > 1:
        raise ValueError("风险限额无效")
    return {
        "schema": SCHEMA,
        "id": ident or uuid.uuid4().hex,
        "name": title,
        "created": _stamp(created),
        "updated": _stamp(created),
        "capital": cash,
        "cash": cash,
        "positions": {},
        "trades": [],
        "limits": merged,
        "turnover": 0.0,
        "realizedPnl": 0.0,
    }


def _mark(book, prices=None):
    prices = prices or {}
    rows = []
    gross = 0.0
    net = 0.0
    equity = float(book["cash"])
    for symbol, pos in sorted(book.get("positions", {}).items()):
        qty = float(pos["qty"])
        price = float(prices.get(symbol, pos.get("last", pos.get("avg", 0))))
        value = qty * price
        basis = qty * float(pos.get("avg", 0))
        gross += abs(value)
        net += value
        equity += value
        rows.append({"symbol": symbol, "qty": qty, "avg": float(pos.get("avg", 0)), "price": price,
                     "marketValue": value, "pnl": value - basis, "weight": None})
    if equity:
        for row in rows:
            row["weight"] = row["marketValue"] / equity
    return equity, gross, net, rows


def risk(book, prices=None):
    equity, gross, net, rows = _mark(book, prices)
    gross_ratio = gross / equity if equity else None
    largest = max((abs(row["weight"] or 0) for row in rows), default=0.0)
    limits = book.get("limits", DEFAULT_LIMITS)
    breaches = []
    if gross_ratio is not None and gross_ratio > limits["maxGross"] + 1e-9:
        breaches.append({"code": "gross", "value": gross_ratio, "limit": limits["maxGross"]})
    if largest > limits["maxNameWeight"] + 1e-9:
        breaches.append({"code": "name", "value": largest, "limit": limits["maxNameWeight"]})
    max_turnover = limits.get("maxTurnover")
    if max_turnover is not None and book.get("turnover", 0) / max(book["capital"], 1) > max_turnover + 1e-9:
        breaches.append({"code": "turnover", "value": book["turnover"] / book["capital"], "limit": max_turnover})
    return {"equity": equity, "cash": float(book["cash"]), "grossExposure": gross,
            "netExposure": net, "grossRatio": gross_ratio, "largestWeight": largest,
            "positions": len(rows), "breaches": breaches, "ok": not breaches}


def trade(book, symbol, side, quantity, price, fee=0, at=None, *, allow_breach=False):
    symbol = str(symbol or "").upper().strip()
    if not SYMBOL.fullmatch(symbol):
        raise ValueError("股票代码无效")
    side = str(side or "").lower()
    if side not in ("buy", "sell"):
        raise ValueError("交易方向必须是 buy 或 sell")
    qty = _number(quantity, "数量", positive=True)
    px = _number(price, "价格", positive=True)
    fee = _number(fee, "费用", nonnegative=True)
    candidate = deepcopy(book)
    pos = candidate["positions"].setdefault(symbol, {"qty": 0.0, "avg": 0.0, "last": px})
    old_qty, old_avg = float(pos["qty"]), float(pos.get("avg", 0))
    notional = qty * px
    if side == "buy":
        total = notional + fee
        if total > candidate["cash"] + 1e-8:
            raise ValueError("现金不足，纸面订单已拒绝")
        candidate["cash"] -= total
        pos["avg"] = (old_qty * old_avg + notional) / (old_qty + qty)
        pos["qty"] = old_qty + qty
        realized = 0.0
    else:
        if qty > old_qty + 1e-8:
            raise ValueError("持仓不足，纸面订单已拒绝")
        candidate["cash"] += notional - fee
        realized = (px - old_avg) * qty - fee
        pos["qty"] = old_qty - qty
        if pos["qty"] <= 1e-8:
            candidate["positions"].pop(symbol, None)
        candidate["realizedPnl"] += realized
    if symbol in candidate["positions"]:
        candidate["positions"][symbol]["last"] = px
    candidate["turnover"] += notional
    candidate["trades"].append({"id": uuid.uuid4().hex, "at": _stamp(at), "symbol": symbol,
                                "side": side, "quantity": qty, "price": px,
                                "notional": notional, "fee": fee, "realizedPnl": realized})
    candidate["updated"] = _stamp(at)
    report = risk(candidate)
    if report["breaches"] and not allow_breach:
        raise ValueError("触发风险限额: " + ",".join(x["code"] for x in report["breaches"]))
    return candidate


def snapshot(book, prices=None):
    equity, gross, net, rows = _mark(book, prices)
    report = risk(book, prices)
    return {"schema": SCHEMA, "id": book["id"], "name": book["name"], "updated": book["updated"],
            "capital": book["capital"], "cash": book["cash"], "equity": equity,
            "realizedPnl": book.get("realizedPnl", 0.0), "turnover": book.get("turnover", 0.0),
            "positions": rows, "trades": len(book.get("trades", [])), "risk": report,
            "limits": book.get("limits", DEFAULT_LIMITS)}
