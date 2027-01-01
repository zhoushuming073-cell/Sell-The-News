"""Point-in-time feedback for Agent research predictions.

The existing ``agent_call`` and ``agent_outcome`` tables remain the source of
truth for forward-only reviews.  This module projects settled pairs into
``memory_fact`` rows so calibration and replay can use the same PIT API as
other Agent evidence.
"""
from __future__ import annotations

import datetime as dt
import math
from statistics import mean
from typing import Any

import memory
from common import stamp


def _cutoff(value: str | None) -> str:
    return stamp(value) if value else dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _probability(value: float) -> float:
    """Map a 0-100 research rating to a bounded event probability."""
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0.5
    # A 20-point move is one logit.  Keep this monotonic and deterministic.
    return 1.0 / (1.0 + math.exp(-max(-8.0, min(8.0, (score - 50.0) / 20.0))))


def _row_feedback(row: Any) -> dict[str, Any]:
    """Build feedback from a joined agent_call/agent_outcome row."""
    body = __import__("json").loads(row[3])
    outcome = __import__("json").loads(row[6])
    actual = float(outcome.get("actual", 0.0))
    value = float(body.get("value", 50.0))
    probability = _probability(value)
    target = 1 if actual > 0 else 0
    brier = (probability - target) ** 2
    return {
        "symbol": row[0],
        "horizon": row[1],
        "entry": row[2],
        "issued": row[4],
        "snap": row[5],
        "predicted_value": value,
        "predicted_probability": round(probability, 8),
        "target": target,
        "actual_return": actual,
        "spy_return": float(outcome.get("spy", 0.0)),
        "excess_return": actual - float(outcome.get("spy", 0.0)),
        "brier": round(brier, 8),
        "hit": bool((value > 50 and actual > 0) or (value < 50 and actual < 0) or (value == 50)),
        "exit": row[7],
        "settled": row[8],
        "available_at": row[8],
    }


def _joined_rows(store_or_db: Any, *, symbol: str | None = None, horizon: str | None = None, as_of: str | None = None):
    db = getattr(store_or_db, "db", store_or_db)
    cutoff = _cutoff(as_of)
    where = ["o.settled<=?", "c.issued<=?"]
    args: list[Any] = [cutoff, cutoff]
    if symbol:
        where.append("c.symbol=?")
        args.append(symbol)
    if horizon:
        where.append("c.horizon=?")
        args.append(horizon)
    return db.execute(
        f"""SELECT c.symbol,c.horizon,c.entry,c.body,c.issued,c.snap,
                   o.body,o.exit,o.settled
            FROM agent_call c JOIN agent_outcome o
              ON c.symbol=o.symbol AND c.horizon=o.horizon AND c.entry=o.entry
           WHERE {' AND '.join(where)}
           ORDER BY o.settled,c.entry""",
        args,
    ).fetchall()


def remember_feedback(store_or_db: Any, *, symbol: str | None = None, horizon: str | None = None, as_of: str | None = None) -> list[dict[str, Any]]:
    """Project settled reviews into immutable ``prediction_feedback`` facts."""
    db = getattr(store_or_db, "db", store_or_db)
    rows = []
    for row in _joined_rows(db, symbol=symbol, horizon=horizon, as_of=as_of):
        item = _row_feedback(row)
        fact_id = memory.add_fact(
            db,
            entity_type="symbol",
            entity_key=item["symbol"],
            fact_type="prediction_feedback",
            value=item,
            valid_from=item["entry"],
            available_at=item["available_at"],
            observed_at=item["available_at"],
            source="agent_outcome",
            source_ref=f"{item['symbol']}:{item['horizon']}:{item['entry']}",
            confidence=1.0,
        )
        item["memory_fact_id"] = fact_id
        rows.append(item)
    return rows


def feedback(store_or_db: Any, *, symbol: str | None = None, horizon: str | None = None, as_of: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    """Read feedback facts visible at a replay cutoff.

    Calling ``remember_feedback`` first is optional.  Existing Agent outcome
    rows are projected lazily when no memory fact has been written yet.
    """
    db = getattr(store_or_db, "db", store_or_db)
    memory.setup(db)
    rows = memory.facts(db, entity_type="symbol", entity_key=symbol, fact_type="prediction_feedback", as_of=as_of, limit=limit) if symbol else []
    if not rows and (symbol or horizon):
        remember_feedback(db, symbol=symbol, horizon=horizon, as_of=as_of)
        rows = memory.facts(db, entity_type="symbol", entity_key=symbol, fact_type="prediction_feedback", as_of=as_of, limit=limit) if symbol else []
    if horizon:
        rows = [r for r in rows if r["value"].get("horizon") == horizon]
    return [r["value"] | {"memory_fact_id": r["id"]} for r in rows[:limit]]


def summary(store_or_db: Any, *, symbol: str | None = None, horizon: str | None = None, as_of: str | None = None) -> dict[str, Any]:
    rows = feedback(store_or_db, symbol=symbol, horizon=horizon, as_of=as_of)
    if not rows:
        return {"count": 0, "hit_rate": None, "brier": None, "mean_return": None, "calibration": []}
    bins = []
    for lower in (0.0, 0.2, 0.4, 0.6, 0.8):
        group = [r for r in rows if lower <= r["predicted_probability"] < lower + 0.2 or (lower == 0.8 and r["predicted_probability"] <= 1.0)]
        if group:
            bins.append({"lower": lower, "upper": min(1.0, lower + 0.2), "n": len(group), "predicted": round(mean(r["predicted_probability"] for r in group), 6), "actual": round(mean(r["target"] for r in group), 6)})
    return {
        "count": len(rows),
        "hit_rate": round(mean(1.0 if r["hit"] else 0.0 for r in rows), 6),
        "brier": round(mean(r["brier"] for r in rows), 8),
        "mean_return": round(mean(r["actual_return"] for r in rows), 8),
        "calibration": bins,
    }
