"""Deterministic conflict handling for point-in-time memory facts.

Facts from different sources are retained in ``memory_fact``.  This module
never overwrites one source with another.  It groups the visible rows and
returns a weighted consensus together with disagreement evidence so an Agent
can lower confidence when sources conflict.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
from collections import defaultdict
from typing import Any, Iterable

try:
    import memory
    from common import now, stamp
except ImportError:  # pragma: no cover
    from . import memory
    from .common import now, stamp

_DIRECTION_TEXT = {
    "positive": 1.0,
    "positive": 1.0,
    "bullish": 1.0,
    "up": 1.0,
    "利好": 1.0,
    "正面": 1.0,
    "看涨": 1.0,
    "negative": -1.0,
    "bearish": -1.0,
    "down": -1.0,
    "利空": -1.0,
    "负面": -1.0,
    "看跌": -1.0,
    "neutral": 0.0,
    "中性": 0.0,
}


def _cutoff(value: str | None) -> str:
    return stamp(value) if value else now()


def _direction(value: Any) -> float | None:
    """Extract a bounded directional signal from common fact payloads."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if math.isfinite(float(value)):
            return max(-1.0, min(1.0, float(value)))
        return None
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in _DIRECTION_TEXT:
            return _DIRECTION_TEXT[text]
        try:
            return _direction(float(text))
        except ValueError:
            return None
    if isinstance(value, dict):
        for key in ("direction", "score", "sentiment", "signal", "value"):
            if key in value:
                found = _direction(value[key])
                if found is not None:
                    return found
    return None


def _visible_rows(
    store_or_db: Any,
    *,
    entity_type: str,
    entity_key: str,
    fact_type: str | None,
    as_of: str,
    limit: int,
) -> list[dict[str, Any]]:
    db = getattr(store_or_db, "db", store_or_db)
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_fact'"
    ).fetchone():
        memory.setup(db)
    args: list[Any] = [entity_type, entity_key, as_of, as_of, as_of]
    where = (
        "entity_type=? AND entity_key=? AND available_at<=? "
        "AND (valid_from IS NULL OR valid_from<=?) "
        "AND (valid_to IS NULL OR valid_to>?)"
    )
    if fact_type:
        where += " AND fact_type=?"
        args.append(fact_type)
    args.append(max(1, min(int(limit), 5000)))
    rows = db.execute(
        f"""SELECT id,entity_type,entity_key,fact_type,value,valid_from,
                   valid_to,available_at,observed_at,source,source_ref,
                   confidence,revision_of,created_at
            FROM memory_fact WHERE {where}
            ORDER BY fact_type,COALESCE(valid_from,''),available_at DESC,id DESC
            LIMIT ?""",
        args,
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["value"] = json.loads(item["value"])
        item["direction"] = _direction(item["value"])
        result.append(item)
    return result


def _group_key(row: dict[str, Any]) -> tuple[str, str]:
    return row["fact_type"], row.get("valid_from") or ""


def _summarize(key: tuple[str, str], rows: list[dict[str, Any]]) -> dict[str, Any]:
    directional = [r for r in rows if r["direction"] is not None]
    weights = [max(0.0, min(1.0, float(r.get("confidence", 0)))) for r in directional]
    total = sum(weights)
    if not directional or total <= 0:
        return {
            "fact_type": key[0],
            "valid_from": key[1] or None,
            "status": "undirected",
            "consensus": None,
            "confidence": 0.0,
            "dispersion": 0.0,
            "sources": [r["source"] for r in rows],
            "facts": rows,
        }
    weighted = sum(r["direction"] * w for r, w in zip(directional, weights)) / total
    variance = sum(w * (r["direction"] - weighted) ** 2 for r, w in zip(directional, weights)) / total
    dispersion = min(1.0, math.sqrt(max(0.0, variance)))
    positive = sum(w for r, w in zip(directional, weights) if r["direction"] > 0.05)
    negative = sum(w for r, w in zip(directional, weights) if r["direction"] < -0.05)
    opposing = positive > 0 and negative > 0
    status = "conflict" if opposing and min(positive, negative) / total >= 0.15 else "consensus"
    direction = "positive" if weighted > 0.05 else "negative" if weighted < -0.05 else "neutral"
    confidence = max(0.0, min(1.0, (total / len(directional)) * (1.0 - 0.6 * dispersion)))
    return {
        "fact_type": key[0],
        "valid_from": key[1] or None,
        "status": status,
        "consensus": round(weighted, 6),
        "direction": direction,
        "confidence": round(confidence, 6),
        "dispersion": round(dispersion, 6),
        "sources": sorted({r["source"] for r in rows}),
        "source_count": len(rows),
        "recommendation": (
            "保留相反证据并降低置信度"
            if status == "conflict"
            else f"采用{direction}共识"
        ),
        "facts": rows,
    }


def resolve(
    store_or_db: Any,
    *,
    entity_type: str,
    entity_key: str,
    fact_type: str | None = None,
    as_of: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Return source-preserving consensus groups visible at ``as_of``."""
    rows = _visible_rows(
        store_or_db,
        entity_type=entity_type,
        entity_key=entity_key,
        fact_type=fact_type,
        as_of=_cutoff(as_of),
        limit=limit,
    )
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[_group_key(row)].append(row)
    return [_summarize(key, values) for key, values in sorted(groups.items())]


def conflicts(
    store_or_db: Any,
    *,
    entity_type: str,
    entity_key: str,
    fact_type: str | None = None,
    as_of: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Return only groups with materially opposing directional evidence."""
    return [
        row
        for row in resolve(
            store_or_db,
            entity_type=entity_type,
            entity_key=entity_key,
            fact_type=fact_type,
            as_of=as_of,
            limit=limit,
        )
        if row["status"] == "conflict"
    ]


def explain(store_or_db: Any, *, entity_type: str, entity_key: str, fact_type: str, as_of: str | None = None) -> dict[str, Any]:
    """Return one compact, serializable conflict explanation for UI/Agent use."""
    groups = resolve(
        store_or_db,
        entity_type=entity_type,
        entity_key=entity_key,
        fact_type=fact_type,
        as_of=as_of,
    )
    if not groups:
        return {
            "fact_type": fact_type,
            "status": "missing",
            "consensus": None,
            "confidence": 0.0,
            "evidence": [],
        }
    row = groups[0]
    return {
        "fact_type": row["fact_type"],
        "valid_from": row["valid_from"],
        "status": row["status"],
        "consensus": row["consensus"],
        "direction": row.get("direction"),
        "confidence": row["confidence"],
        "dispersion": row["dispersion"],
        "recommendation": row["recommendation"],
        "evidence": [
            {
                "source": fact["source"],
                "source_ref": fact.get("source_ref"),
                "available_at": fact["available_at"],
                "direction": fact.get("direction"),
                "confidence": fact.get("confidence"),
                "value": fact["value"],
            }
            for fact in row["facts"]
        ],
    }
